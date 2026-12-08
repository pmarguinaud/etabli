# etabli: administrator's guide

`etabli` installs, below one directory per machine (`[paths] root`):

* container images (Ubuntu, from a fixed apt snapshot), built on another machine;
* compilers (NVHPC, ROCm, Intel oneAPI) and their libraries (UCX, OpenMPI, HDF5, NetCDF, MKL), built **inside** the image;
* modulefiles for them, used inside the image, and one host modulefile that puts `etabli` in `PATH`.

Everything is a subcommand of `etabli`; nobody has to enter the container by hand to install anything.

```
<root>/                                   e.g. /opt/softs/etabli
├── code/v1.0/                            this repository, one directory per release
├── modulefiles-host/etabli/v1.0          host module (etabli host-module)
├── sources/                              downloaded tarballs and installers, shared by all labels
└── ubuntu-26.04-20260610/                one label = one image lineage
    ├── images/{r1.sif,r2.sif,current}    revisions; current -> the one used
    ├── compilers/{nvhpc/26.9,rocm/24.3.0,intel/2026.1}
    ├── libs/core/{ucx/1.17.0,mkl/2026.0}
    ├── libs/<compiler>-<version>/{openmpi,hdf5,netcdf-c,netcdf-fortran}/<version>
    └── modulefiles/{core,<compiler>-<version>}/...
```

## 0. Requirements

* Python ≥ 3.6 (standard library only), bash, Singularity CE ≥ 4.0 or Apptainer.
* On the machine that builds images only: `--fakeroot` (or a `/etc/subuid` entry), network access to
  `snapshot.ubuntu.com` and Docker Hub (proxy allowed).
* On the target machine: network access (proxy allowed) to the download sites of the catalogue, or the files copied
  by hand into `<root>/sources` (they are checked against their sha256 either way).
* Disk: about 100 GB below `<root>` for the three compilers and their libraries, and about 60 GB in `[paths] tmp` while NVHPC is
  being installed.

## 1. Install the code and configure the site

```
mkdir -p /opt/softs/etabli/code
git clone --branch v1.0 https://github.com/pmarguinaud/etabli /opt/softs/etabli/code/v1.0
# or: unpack the release tarball there
```

The site file `etc/sites/<site>.ini` (here `belenos.ini`, `taranis.ini`) holds everything that depends on the machine:

```ini
[site]
hosts = belenos* belenoslogin*         # host names that select this file

[paths]
root    = /opt/softs/etabli            # everything goes below
tmp     = /scratch/work/${env:USER}/etabli   # build trees: large, temporary

[build]
nthread = 32
proxy   = http://proxy.meteo.fr:11011  # downloads
group   =                              # optional: chgrp of installed trees
on_failure = ask                       # see section 5

[run]
binds = /scratch                       # bound in shell/exec when they exist
```

Check with `etabli config`. Local changes that should not go back into the repository can live in an extra file named by
`ETABLI_CONFIG=/path/to/local.ini`.

Write the host module and link it into the site's module tree:

```
/opt/softs/etabli/code/v1.0/bin/etabli host-module
# -> /opt/softs/etabli/modulefiles-host/etabli/0.1.0 ; then, for example:
ln -s /opt/softs/etabli/modulefiles-host/etabli /opt/softs/modulefiles/etabli
module load etabli
```

## 2. Install an image (task 1)

The image is built on another machine (any machine with Singularity and fakeroot; the machine does not need to see `/opt/softs`):

```
etabli --site laptop image build                # -> ./ubuntu-26.04-20260610-r1.sif, prints its sha256
```

Copy the `.sif` to the target machine, check its sha256, then:

```
etabli image install ubuntu-26.04-20260610-r1.sif
etabli image list
```

## 3. Add a compiler and its libraries (tasks 2 and 3)

```
etabli catalogue                       # what can be installed
etabli compiler add rocm 24.3.0        # compiler + ucx, openmpi, hdf5, netcdf-c, netcdf-fortran
etabli compiler add intel 2026.1
etabli compiler add nvhpc 26.9         # its MPI (HPC-X) comes with the SDK
etabli libs install mkl/2026.0         # compiler-independent
etabli status
```

* Everything is downloaded first, into `<root>/sources`, and checked against the sha256 of the catalogue.
* Each component is built inside the label's **current** image, then its modulefile is written, then a check step runs
  (compiles and runs small programs). Only then is the component marked installed (`<prefix>/.etabli.json`, with the build log
  next to it in `.etabli.log`) and made read-only.
* Already installed components are skipped, so the same command can be run again after a failure.
* `compiler add ... --no-libs` installs the compiler alone; `etabli libs install rocm/24.3.0` installs (or completes) its libraries;
  `--only hdf5` restricts to one library and those it requires.
* Build output goes to a log; `-v` also shows it on the terminal.
* Only one install at a time per label (a lock); different labels can be installed in parallel.

Times on a 64-core machine: UCX 5 min, OpenMPI ≈ 10 min, HDF5 ≈ 10 min, NetCDF ≈ 5 min, the compilers mostly the time to unpack them.

### New versions

A new compiler or library version is a new section in `etc/catalogue.ini` (URL, sha256, libraries), plus a recipe when the build
changes (`recipes/<name>.sh`). It comes with a new release of the code: install it under `code/<new tag>`, write its host module,
and run `compiler add` with it. Installed components record the code release that built them.

## 4. Upgrade the image (task 4)

Only additions are allowed: a new revision installs extra packages from the same apt snapshot, so compilers and libraries built on rN
keep working on rN+1. On the build machine, add the packages to `image/packages.list` (or use `--add`), and build from the revision
currently installed:

```
etabli --site laptop image build --from ubuntu-26.04-20260610-r1.sif     # -> ...-r2.sif
```

On the target machine:

```
etabli image upgrade ubuntu-26.04-20260610-r2.sif
```

`upgrade` refuses an image that is not current+1, was not built from the current image (sha256), or removes or changes any
package. Running jobs keep the image they started with. `etabli image rollback ubuntu-26.04-20260610 r1` switches back.

A new Ubuntu release or a newer snapshot is a **new label**: a new tree, where compilers and libraries are installed again.

## 5. When a build fails

The driver prints the step that failed, the build directory, the log and its last lines. What happens next depends on
`--on-failure` (or `[build] on_failure`):

| value | |
|---|---|
| `ask` (default) | `shell` if the terminal is interactive, `abort` otherwise (batch jobs, `nohup`, pipes) |
| `shell` | a shell in the same image, in this terminal |
| `xterm` | the same shell in a new xterm (needs `DISPLAY`); etabli waits for it to close |
| `abort` | stop; the build directory is kept |

The shell is the build's own environment: compiler and library modules loaded, `$SRC`, `$BUILD`, `$PREFIX`, `$NTHREAD`, in the
source directory, with the prompt `[etabli debug hdf5/1.14.6 @ configure]`. The recipe's steps are functions:
`etabli_configure`, `etabli_build`, `etabli_install`, `etabli_check` run exactly as the driver runs them; `etabli_log` reads the log.

When the shell exits: **[r]**esume from the failed step (keeping what was changed), **[s]**tart the component again from a fresh
extraction, or **[a]**bort.

After an abort, or a failure in batch:

```
etabli status                                   # lists the failed build
etabli debug rocm-24.3.0/hdf5/1.14.6            # the same shell, later (--xterm for a new window)
etabli libs install rocm/24.3.0 --resume        # restart at the failed step, in the kept build directory
etabli libs install rocm/24.3.0                 # or start that component again from scratch
```

A fix made by hand only counts once the recipe's own steps succeed; for a durable fix, change the recipe (in a new code release).

## 6. What users do

See `USER.md`: `module load etabli`, then `etabli shell` (interactive, with `module load rocm/24.3.0 openmpi hdf5 ...`), or
`etabli exec <command>` in jobs (`srun --mpi=pmix ... etabli exec ./MASTERODB`).
