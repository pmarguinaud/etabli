# etabli: administrator's guide

`etabli` installs, below one directory per machine (`[paths] root`):

* **container images** (Ubuntu, from a fixed apt snapshot), built on another machine and copied here;
* **compilers** (NVHPC, ROCm, Intel oneAPI) and **their libraries** (UCX, OpenMPI, HDF5, NetCDF, MKL), built *inside* the image;
* **modulefiles** for them, used inside the image, and one **host modulefile** that puts `etabli` in `PATH`.

Every operation is an `etabli` subcommand. Nobody has to enter the container by hand to install anything, and nothing needs root.

Where the host system is recent enough (e.g. Red Hat 8 at ECMWF), the same compilers and libraries can also be built and used
**without a container**, in a *native label* (section 9).

Contents: [overview](#overview) · [1. code and site](#1-install-the-code-and-configure-the-site) ·
[2. image](#2-install-an-image) · [3. compilers and libraries](#3-add-a-compiler-and-its-libraries) ·
[4. image upgrade](#4-upgrade-the-image) · [5. failed builds](#5-when-a-build-fails) ·
[6. new code release](#6-a-new-release-of-etabli) · [7. troubleshooting](#7-troubleshooting) · [8. reference](#8-command-reference) ·
[9. without a container](#9-without-a-container-native-labels)

## Overview

```
<root>/                                   /opt/softs/etabli on Belenos and Taranis
├── code/v1.0/                            this repository, one directory per release
├── modulefiles-host/etabli/<version>     host module (etabli host-module)
├── catalogue.ini                         optional: the site's own catalogue sections (section 3)
├── sources/                              downloads (tarballs, installers), shared by all labels
└── ubuntu-26.04-20260610/                a label: one image lineage and everything built with it
    ├── images/
    │   ├── r1.sif  r1.packages.txt  r1.json
    │   ├── r2.sif  ...                   revision 2 = revision 1 + some packages
    │   └── current -> r2.sif             the revision used by etabli shell/exec and by builds
    ├── compilers/{nvhpc/26.9,rocm/24.3.0,intel/2026.1}
    ├── libs/core/{ucx/1.17.0,mkl/2026.0}                                   built once per label
    ├── libs/rocm-24.3.0/{openmpi/5.0.7,hdf5/1.14.6,netcdf-c/4.9.3,netcdf-fortran/4.6.2}
    ├── libs/intel-2026.1/{...same...}
    ├── libs/nvhpc-26.9/{hdf5,netcdf-c,netcdf-fortran}                      (MPI: HPC-X, in the SDK)
    └── modulefiles/{core,rocm-24.3.0,intel-2026.1,nvhpc-26.9}/...
```

The label (`ubuntu-26.04-20260610`: distribution, release, apt snapshot date) is in every path because compilers and libraries link
against the image's glibc, libstdc++ and libgfortran. A new release or snapshot is a new label, where everything is rebuilt, while the old one keeps
working.

The four tasks:

| task | command | where |
|---|---|---|
| install an image | `etabli image build`, then `etabli image install` | build machine, then target |
| add a compiler | `etabli compiler add nvhpc 26.9` | target |
| install libraries | included in `compiler add`; also `etabli libs install ...` | target |
| upgrade the image (add packages) | `etabli image build --from ...`, then `etabli image upgrade` | build machine, then target |

**Space and time** (measured on a 64-core node with a Lustre file system):

| component | installed size | time |
|---|---|---|
| NVHPC 26.9 (+ its HDF5, NetCDF) | 34 GB | 15 min (mostly unpacking 17 GB), + 15 min for the libraries |
| ROCm 24.3.0 | 23 GB | 20 min (unpacking a 10 GB `.tar.bz2` on one core) |
| Intel 2026.1 compilers | 4.6 GB | 5 min |
| MKL 2026.0 | 3.7 GB | 2 min |
| UCX | 60 MB | 5 min |
| OpenMPI 5.0.7, per compiler | 90 MB | 20 min |
| HDF5 + NetCDF-C + NetCDF-Fortran, per compiler | 50 MB | 10–15 min |
| downloads (`sources/`) | 30 GB | depends on the proxy |

Plan for about **100 GB** below `<root>` (downloads included) and **60 GB** free in `[paths] tmp` while NVHPC is being installed.
`etabli` checks free space before each component.

## 1. Install the code and configure the site

Requirements: Python ≥ 3.6 (standard library only), bash, Singularity CE ≥ 4.0 or Apptainer.

```
mkdir -p /opt/softs/etabli/code
git clone --branch v1.0 https://github.com/pmarguinaud/etabli /opt/softs/etabli/code/v1.0
# or unpack the release tarball there
```

The site file (`etc/sites/belenos.ini`, `etc/sites/taranis.ini`, `etc/sites/ecmwf.ini`...) holds everything that depends on the machine. Defaults are in
`etc/sites/default.ini`.

```ini
[site]
hosts = belenos* belenoslogin*          # host names that select this file

[paths]
root = /opt/softs/etabli                # everything is installed below
tmp  = /scratch/work/${env:USER}/etabli # build trees: large, temporary, per admin

[build]
nthread    = 32
proxy      =                            # empty: http(s)_proxy of the environment, if any (Belenos login nodes need none)
group      =                            # optional: chgrp -R of each installed component
on_failure = ask                        # section 5

[run]
runtime = auto                          # auto (default): apptainer, else singularity, from PATH; or apptainer, singularity
binds = /scratch                        # bound in shell/exec when it exists
home  = label                           # the container's home shows ~/<label> and its dotfiles (default); host: the whole home
home_keep = .ssh .gitconfig .config/git .netrc .Xauthority   # entries of the home kept in the container (home = label)
```

With `home = label`, `etabli shell`/`exec` and the build steps run the image with `--home ~/<label>/.etabli/home:$HOME --no-mount
cwd`, and binds of `~/<label>` at its own path, of each dotfile of `~/<label>` in the home, and of each kept entry (USER.md, "Your
home in the image"): builds do not see the installer's `~/.cache`, `~/.local`... It needs a runtime with `--no-mount` (recent SingularityCE, Apptainer; check with `singularity exec --help`) that lets users
choose their home and binds. A site directory bound by `binds` must not contain the users' homes (it would show them whole).

* **`[paths] root` must not be on a purged file system** (Belenos `/scratch`: files not accessed for a while are deleted). A purge
  removes the files nobody reads (headers, CPU-specific kernels, docs) and leaves a broken install that `etabli status` still shows as
  installed. `tmp` (build trees) may be there. etabli sets the access time of every installed file to the install time (vendor
  installers keep months-old times, which a purge takes for unused files): this only gives a fresh install the full delay.
* `${env:NAME}` is an environment variable; `${option}` is another option of the same section.
* `etabli config` prints the site chosen, the files read and the resolved values. **Run it first** on each machine.
* Local settings that should not go back into the repository go in a separate file named by `ETABLI_CONFIG=/path/to/local.ini`.
* `--site NAME` or `ETABLI_SITE=NAME` select a site when the host name does not.

Then write the host module and link it into the site's module tree:

```
/opt/softs/etabli/code/v1.0/bin/etabli host-module
#   -> /opt/softs/etabli/modulefiles-host/etabli/<version>
ln -s /opt/softs/etabli/modulefiles-host/etabli /opt/softs/modulefiles/etabli
module load etabli
etabli config
```

The host module only sets `PATH` and `ETABLI_SITE`, and uses only Environment Modules 3.2 commands.

## 2. Install an image

**On the build machine.** Any Linux machine with Singularity or Apptainer, `--fakeroot` (or a `/etc/subuid` entry), and access to
`snapshot.ubuntu.com` and Docker Hub. It does not need to see `/opt/softs`. Use the same code release as on the target machine.
An image built with Apptainer runs with SingularityCE and the reverse (both write SIF): build where it is convenient.

**Runtime.** `[run] runtime = auto` (the default) takes `apptainer`, else `singularity`, from `PATH`; `runtime = apptainer` or
`singularity` names one, and `runtime_command` a full path. Apptainer also installs itself as `singularity`: etabli asks the command
(`--version`) and passes the container's variables with the prefix it really reads (`APPTAINERENV_` or `SINGULARITYENV_`).

**Build machine under Ubuntu ≥ 23.10 with Apptainer** (unprivileged install from Ubuntu's or Apptainer's `.deb`, no setuid starter).
Ubuntu restricts unprivileged user namespaces with AppArmor (`kernel.apparmor_restrict_unprivileged_userns = 1`); without a profile
for Apptainer, builds fail with `Could not write info to setgroups: Permission denied` and `exec` with `Failed to create container
process: Operation not permitted`. Once, as root:

```
apt install uidmap squashfuse fuse2fs         # newuidmap (needed when the user has a /etc/subuid entry); SIF mounted without extraction
cat > /etc/apparmor.d/apptainer << 'PROFILE'
abi <abi/4.0>,
include <tunables/global>
profile apptainer /usr/lib/x86_64-linux-gnu/apptainer/bin/starter{,-suid} flags=(unconfined) {
  userns,
  include if exists <local/apptainer>
}
PROFILE
apparmor_parser -r /etc/apparmor.d/apptainer
```

(The starter's path: `dpkg -L apptainer | grep bin/starter`; Apptainer's own `.deb` puts it in `/usr/libexec/apptainer/bin`.) When a
build fails, etabli prints these causes if it finds them on the host.

```
etabli --site laptop image build         # about 10 min -> ./ubuntu-26.04-20260610-r1.sif, and its sha256
```

**On the target machine**, after copying the `.sif` (scp, FTP gateway, ...) and checking its sha256:

```
etabli image install ubuntu-26.04-20260610-r1.sif
etabli image list
etabli shell                              # quick check: a shell in the image; exit to leave
```

`install` reads the label and the revision from the image itself. The file is copied: the `.sif` you gave can be deleted afterwards.

**Certificates.** The image trusts Ubuntu's public roots plus the files of `[build] certificates` (site file of the build machine), merged
into `/etc/ssl/certs/ca-certificates.crt`. Its environment points `SSL_CERT_FILE`, `CURL_CA_BUNDLE`, `REQUESTS_CA_BUNDLE`,
`GIT_SSL_CAINFO` and `SSL_CERT_DIR` there, overriding the host's values (`/etc/pki/...` on RHEL, absent from the image); `ca_bundle`
in `image/base.ini` sets the path. A site whose proxy intercepts TLS with its own CA must add that CA to `[build] certificates`
(new label or revision), or point a user to another bundle with `SINGULARITYENV_SSL_CERT_FILE` (`APPTAINERENV_...`), which overrides the
image's environment.
A path written `?path` in `[build] certificates` is optional: added when the file exists on the build machine, otherwise skipped
with a warning, so that one site file serves machines with and without the site's certificates. `image build` prints the
certificates it adds.

## 3. Add a compiler and its libraries

```
etabli catalogue                          # what can be installed, with which libraries
etabli compiler add rocm 24.3.0           # compiler + ucx, openmpi, hdf5, netcdf-c, netcdf-fortran
etabli compiler add intel 2026.1          # same libraries
etabli compiler add nvhpc 26.9            # hdf5, netcdf-c, netcdf-fortran (MPI is HPC-X, in the SDK)
etabli libs install mkl/2026.0            # independent of the compiler
etabli status
```

Long installs are best run under `nohup` or in `screen`/`tmux`. In batch, a failure stops the install and keeps the build
directory for later (section 5).

What happens, for each component, in order:

1. everything needed is **downloaded** first, into `<root>/sources`, and checked against the sha256 of the catalogue (or, for a
   version without one, against the sha256 recorded at its first download). A missing file or a wrong checksum stops before hours
   of building;
2. free space is checked;
3. the recipe's steps run **inside the current image**, with `--cleanenv`: `extract`, `configure`, `build`, `install`;
4. the **modulefile** is written;
5. the `check` step loads the module and compiles and runs small C, Fortran and MPI programs;
6. the component is **marked installed** (`<prefix>/.etabli.json`, with the build log in `<prefix>/.etabli.log`), made read-only,
   and its build directory is removed. On a parallel file system (Lustre) each permission change or deletion waits for the
   metadata server: etabli runs 8 `chmod` at a time, and before deleting changes only the directories that are not writable. On
   ECMWF's `$SCRATCH` (5,000 files): read-only 55 s → 7 s, deletion 36 s → 2 s. NVHPC (46,000 files) and ROCm (39,000) still take
   a while.

Useful variants:

* Components already installed are skipped, so after a failure **run the same command again**.
* `compiler add ... --no-libs` installs the compiler alone. `etabli libs install rocm/24.3.0` then installs (or completes) its libraries.
* `libs install rocm/24.3.0 --only netcdf-fortran` builds only that library and those it requires.
* `-v` shows the build output on the terminal as well. It always goes to the log.
* One install at a time per label (a lock). Another admin's install is refused with a clear message; `etabli status` shows `building?`.

The modulefiles form a hierarchy: users load a compiler, which makes its libraries visible. See `USER.md`.

The `nvhpc` module wraps the SDK's `nvhpc-hpcx-cuda12` modulefile (catalogue key `sdk_module`), with CUDA 12.9 as the default for the
compilers and `nvcc`: the V100 GPUs are not supported by CUDA 13, the SDK's newest. MPI, NCCL, NVSHMEM and the math libraries are
then their CUDA 12 builds.

**Variants.** An NVHPC SDK has several CUDA, and several HPC-X (Open MPI) for some of them: one modulefile of its own for each,
`modulefiles/nvhpc-hpcx[-<hpcx>]-cuda<major>`. With `variants = auto` (`[nvhpc]`), etabli reads them in each installed version and
makes one module per (CUDA, HPC-X), named after their versions. For 26.11:

| module | CUDA | HPC-X (Open MPI) | SDK modulefile |
|---|---|---|---|
| `nvhpc/26.11` = `nvhpc/26.11-cuda12.9` = `nvhpc/26.11-cuda12.9-hpcx2.50` | 12.9 | 2.50 (5.0) | `nvhpc-hpcx-cuda12` |
| `nvhpc/26.11-cuda12.9-hpcx2.20` | 12.9 | 2.20 (4.1) | `nvhpc-hpcx-2.20-cuda12` |
| `nvhpc/26.11-cuda13.4` = `nvhpc/26.11-cuda13.4-hpcx2.50` | 13.4 | 2.50 (5.0) | `nvhpc-hpcx-cuda13` |

* `nvhpc/<version>` is the pair of the catalogue's `cuda` and `sdk_module` (12.9, for the V100s). For each other CUDA, the newest
  HPC-X is `-cuda<cuda>`; the others are `-cuda<cuda>-hpcx<hpcx>`. Every module has a name with both versions: the others are aliases
  (`module-alias` lines in `modulefiles/core/nvhpc/.modulerc`, which also makes `nvhpc/<version>` the default of `module load nvhpc`).
  The SDK's `-openmpi4`/`-openmpi5` modulefiles, which only choose an Open MPI inside the newest HPC-X, are left out.
* Another version gets the names of its own CUDA and HPC-X, with no change to the catalogue. A name resolves once its version is
  installed: `etabli compiler add nvhpc 26.11-cuda13.4` before `nvhpc 26.11` is refused.
* A variant builds nothing: it uses the libraries of `nvhpc/26.11` (`libs/nvhpc-26.11/...`), which use neither MPI nor CUDA (HDF5 and
  NetCDF are serial); their modulefiles require any `nvhpc` module (`prereq nvhpc`), and are seen only when an `nvhpc/26.11` module
  is loaded. A library built with MPI or CUDA would need one build per variant: not supported.
* A site without GPU that CUDA 13 supports (Belenos, Taranis: V100) leaves them out in `<root>/catalogue.ini`:

  ```ini
  [nvhpc]
  variants_exclude = cuda13*
  ```

**CUDA 12 and recent images.** On an image with glibc ≥ 2.41 (Ubuntu 26.04: 2.43), `nvcc` of CUDA 12 cannot compile even an empty
`.cu` file: glibc declares the C23 functions `sinpi`, `sinpif`, `cospi`, `cospif` (2.41), `rsqrt`, `rsqrtf` (2.42) with `noexcept`,
CUDA 12's `crt/math_functions.h` declares them without ("exception specification is incompatible with that of previous function").
NVIDIA fixed this in CUDA 13 only, which does not support the V100s. The `install` step of the `nvhpc` recipe therefore runs
`recipes/cuda-glibc-math.pl` on each CUDA of the SDK: it makes the same change as NVIDIA in `crt/math_functions.h` and `.hpp` (the
declarations get glibc's specifier when glibc declares the functions, so the headers are unchanged with an older glibc), keeps the
originals as `*.etabli-orig`, leaves alone the CUDA that already have the fix, and refuses headers it does not recognise. It can also be
run by hand on an installed SDK (`perl recipes/cuda-glibc-math.pl <sdk>/Linux_x86_64/<version>/cuda/12.9/targets/x86_64-linux/include`):
it restores the read-only modes, and a second run changes nothing.

`nvcc` of CUDA 12 also refuses gcc > 14, and gcc 15's libstdc++ does not parse with it even when forced
(`-allow-unsupported-compiler`): such an image needs an older `g++-<N>` (Ubuntu 26.04: the packages `gcc-14 g++-14
gfortran-14`). When it writes an `nvhpc` modulefile, etabli asks `nvcc` of its CUDA, in the current image, for the first host
compiler it accepts (`g++`, then the newest `g++-<N>`); when it is not `g++`, the modulefile sets `NVCC_CCBIN` to it (`nvcc` uses it
when there is no `-ccbin`, and CMake through `nvcc`). Here: `NVCC_CCBIN=g++-14` for CUDA 12.9, nothing for CUDA 13.4. The catalogue
key `nvcc_ccbin` changes this (`[nvhpc]` or `[nvhpc <version>]` in `<root>/catalogue.ini`): `auto` (default), `none`, or the
compiler to set. `image upgrade` and `image rollback` rewrite the label's modulefiles (`modules refresh`), since the answer depends
on the image. The `check` step compiles and runs a small `.cu` file with the first host compiler `nvcc` accepts; when there is none,
it only warns, since the rest of the SDK works without `nvcc`.

  The alias of a variant left out is left out too.
* `compiler add` writes the modulefiles of the variants; `modules refresh` rewrites them (after a code upgrade, or a change of
  `variants_exclude`), and removes those it wrote for variants that are no longer there.
* Variants can also be given by hand, for another compiler: `variants = <name> ...`, with `variant.<name> = key=value ...` (settings
  replacing the compiler's, e.g. `cuda=13.4 sdk_module=nvhpc-hpcx-cuda13`), and `aliases = <alias> <alias>=<variant> ...`. A name is
  words of letters, digits, `_` and `.`, joined by `-`. A variant whose modulefile would use a path the install lacks is left out,
  with a warning.

### Versions that are not in the catalogue

`etabli catalogue` shows two kinds of lines: versions (`nvhpc 26.9`), and products marked `*` whose download URL is a template (or is
found in a directory listing, for ROCm), for which **any version** can be installed:

```
nvhpc     *        compiler   libs: hdf5/1.14.6 ...   [any version: https://.../hpc-sdk/${version}/nvhpc_20${major}_${nodot}_...]
nvhpc     26.9     compiler   libs: hdf5/1.14.6 ...

etabli compiler add nvhpc 27.1            # no new etabli release needed
```

NVHPC, UCX, OpenMPI, HDF5 and NetCDF have URL templates. ROCm's file names carry a build number and a hash
(`therock-afar-24.4.0-multiarch-10.3.0-a71da8f.tar.bz2`), so `[rocm]` gives instead the download directory (`index`) and a `pattern`:
etabli reads the listing and takes the one file that matches `therock-afar-<version>-multiarch-*.tar.bz2`. None, or several, stop the
install with the names found; give the `url` in a `[rocm <version>]` section then. A matching file already in `<root>/sources` is used
without reading the listing. Intel and MKL have neither (hashed URLs, no public listing): one section per version.

ROCm 24.4.0 and later: AMD's notes say that the CMA transport of UCX ≤ 1.22 is broken with them; until UCX 1.23, jobs must set
`UCX_TLS=^cma`. etabli does not set it.

* **sha256.** A version of the catalogue has its sha256 pinned. A version made from a template has none: etabli prints the sha256 of
  the first download and records it in `<root>/sources/<file>.sha256`; every later install (other labels, other compilers) must
  match it. Compare it with the vendor's checksum when one is published.
* **Defaults.** A version made from a template takes the settings of its product (`[nvhpc]`: `cuda = 12.9`, `libs`, `disk`...). If they
  do not suit it, the recipe's `check` step fails and nothing is marked installed: give the right values in a section for that version.
* **The site's own sections** go in `<root>/catalogue.ini`, read after the catalogue of the code release; a key given there wins:

  ```ini
  [nvhpc 27.1]
  sha256 = 0123...                  # pin it (optional)
  cuda   = 13.4                     # override a default of [nvhpc]

  [rocm 25.0.0]                     # a product without a template: the whole section
  kind   = compiler
  url    = https://repo.radeon.com/...
  sha256 = ...
  disk   = 40
  libs   = ucx/1.17.0 openmpi/5.0.7 hdf5/1.14.6 netcdf-c/4.9.3 netcdf-fortran/4.6.2
  ```

  `etabli catalogue` lists the files read. The keys are described at the top of `etc/catalogue.ini`. A section that needs a recipe
  change still needs a new release (section 6).

### Downloads without network access

Copy the files named by `etabli catalogue` / `etc/catalogue.ini` (`file`, or the end of `url`, with the version filled in) into
`<root>/sources`. They are checked against their sha256 like downloads; for a version without a pinned sha256, the copy's sha256 is recorded.

### What the Intel installer adds

The oneAPI installer is asked for the C/C++ and Fortran compilers only, but it also installs MKL, Intel MPI, IPP and TBB as dependencies
in `compilers/intel/2026.1`. The `intel` module ignores them (the check step makes sure): MKL is the `mkl` module (the standalone
installer), and MPI is `openmpi`.

The standalone MKL installer, too, installs Intel MPI next to MKL, TBB and the OpenMP runtime. The `mkl` module sets everything but
Intel MPI (`setvars.sh --config=etabli-setvars.cfg`, `mpi=exclude`), whose `mpirun` would otherwise hide OpenMPI's; its check step
makes sure. An MKL installed before this change must be installed again (its prefix has no `etabli-setvars.cfg`).

## 4. Upgrade the image

Only **additions** are allowed. A new revision installs extra packages from the same apt snapshot, so everything built with rN keeps working with
rN+1.

On the build machine, add the packages at the end of `image/packages.list` (in a new code release, or with `--add pkg1,pkg2` for a
test), and build from the revision installed on the target:

```
etabli --site laptop image build --from ubuntu-26.04-20260610-r1.sif    # -> ...-r2.sif
```

If you no longer have `r1.sif`, copy `<root>/ubuntu-26.04-20260610/images/r1.sif` back from the target.

On the target:

```
etabli image upgrade ubuntu-26.04-20260610-r2.sif
etabli image list                          # * marks the current revision
```

An image built by an older release of etabli may lack the CA variables (section 2): its next revision adds them, even when no package
is new (`image build --from` says `environment to add`). The parent's environment (`LANG`, ...) is kept: the new revision repeats it.

`upgrade` refuses an image whose label differs, whose revision is not current+1, that was not built from the current image (its parent sha256),
or that removes or changes any installed package. It lists what is added. It then rewrites the label's modulefiles (`modules
refresh`): some depend on the image (`NVCC_CCBIN`, section 3). `image rollback` does too.

* Jobs already running keep the image they started with. New `etabli shell`/`exec` use the new one.
* `etabli image rollback ubuntu-26.04-20260610 r1` makes r1 current again; `--revision r1` pins a revision for one command.
* A newer Ubuntu release or snapshot is a **new label** (`image build` with a new `image/base.ini`), installed next to the old one:
  then `compiler add` again for that label (`--label`).

## 5. When a build fails

The driver prints the step that failed, the build directory, the log, and the log's last lines. What happens next depends on
`--on-failure` (or `[build] on_failure`):

| value | |
|---|---|
| `ask` (default) | `shell` if the terminal is interactive, `abort` otherwise (`nohup`, batch, pipes) |
| `shell` | a shell in the same image, in this terminal |
| `xterm` | the same shell in a new xterm (needs `DISPLAY`); etabli waits until it is closed |
| `abort` | stop, and keep the build directory |

The shell is the build's own environment: the compiler and library modules are loaded, with `$SRC`, `$BUILD`, `$PREFIX` and `$NTHREAD` set, in the
source directory, and with the prompt `[etabli debug hdf5/1.14.6 @ configure]`. In it:

* `etabli_configure`, `etabli_build`, `etabli_install`, `etabli_check` run a step **exactly as the driver does** (subshell,
  `set -e -x`, in `$BUILD`);
* `etabli_log` reads the log; `type step_configure` shows what the recipe does;
* you can fix things by hand: edit a file in `$SRC`, run a command with other flags, and so on.

After `exit`, etabli asks: **[r]**esume from the failed step (keeping your changes), **[s]**tart the component again from a fresh
extraction, or **[a]**bort.

Later (after an abort, or a failure in batch):

```
etabli status                                 # failed components and the step they stopped at
etabli debug rocm-24.3.0/hdf5/1.14.6          # the same shell, now (--xterm: in a new window)
etabli libs install rocm/24.3.0 --resume      # continue at the failed step, in the kept build directory
etabli libs install rocm/24.3.0               # or rebuild that component from scratch
```

`etabli debug` accepts any unambiguous end of the component name (`hdf5/1.14.6` if only one compiler failed on it).

* Build directories are in `[paths] tmp`, which is per admin on Belenos/Taranis. An admin only sees their own failed builds.
* A fix made by hand only counts once the recipe's own steps succeed. To make it last, report it so that the recipe is changed in
  the next release, or test a modified recipe without a release by copying `recipes/<name>.sh` elsewhere and setting
  `recipe = /path/to/it.sh` in a file named by `ETABLI_CATALOGUE=/path/to/test.ini` (read after the other catalogues), e.g.
  `[hdf5 1.14.6]` with only the `recipe` line.

## 6. A new release of etabli

New versions do not need a release when the product has a URL template or a listing, or when a section in `<root>/catalogue.ini` is enough
(section 3). A release brings recipe changes, new products, and pinned sha256 for the versions that were tested:

```
git clone --branch v1.1 https://github.com/pmarguinaud/etabli /opt/softs/etabli/code/v1.1
/opt/softs/etabli/code/v1.1/bin/etabli host-module        # writes modulefiles-host/etabli/<new version>
module switch etabli etabli/<new version>
etabli modules refresh                                    # modulefiles of installed components, as the new release writes them
```

Each installed component records the release that built it (`etabli status`). Older releases can be removed once their host module is
no longer used.

## 7. Troubleshooting

| symptom | what to do |
|---|---|
| `[paths] root is not set` / wrong paths | `etabli config`: which site and files were used; `--site` or `ETABLI_SITE` |
| `label ... is locked by another etabli process` | another install runs in that label (`etabli status`); wait. A lock is released when its process ends, even killed |
| sha256 mismatch | the file in `<root>/sources` differs from the catalogue or from `<file>.sha256`, recorded at its first download: delete the file (and the `.sha256`) to download again, after checking the vendor's checksum |
| `X Y is not in the catalogue` | the product has no URL template nor listing (Intel, MKL): add a `[X Y]` section to `<root>/catalogue.ini` (section 3) |
| `no file matching ...` / `several files match ...` (ROCm) | that version is not in AMD's listing under that name: give its `url` in a `[rocm X]` section |
| download times out | `[build] proxy` unreachable from this node, or needed and missing: try `curl -I <url>` with and without it |
| download fails | check the URL (`etabli catalogue`); or put the file in `<root>/sources` by hand |
| `needs about N GB` | free space in `[paths] tmp` or `[paths] root` |
| a component shows `partial` | an install was interrupted: the next install removes and rebuilds it |
| programs fail with `GLIBC_...` errors in the container | a host `LD_PRELOAD` reached the container: list the variable in `[run] unset_env` |
| curl, git or Python `requests` fail on certificates in the container | the image lacks the CA variables and the host's (e.g. `CURL_CA_BUNDLE=/etc/pki/...`) reached it: build the next revision (section 4); or a TLS proxy's CA is missing (section 2) |
| `image build` fails with `setgroups: Permission denied`, `newuidmap was not found` or `Operation not permitted` | the build machine's user namespaces: section 2, "Build machine under Ubuntu" |
| `module: command not found` in a script under `etabli exec` | the script is not run by bash (`sh script`): use `bash script` or a `#!/bin/bash` line |
| removing a component | not a command yet: `chmod -R u+w <prefix> && rm -rf <prefix>`, and remove its modulefile |

Every runtime command can be printed: `etabli exec --print true`. The build log of an installed component is `<prefix>/.etabli.log`.

## 8. Command reference

```
etabli [--site SITE] config
etabli [--site SITE] image build [--from PARENT.sif] [--add PKG,...] [-o PATH] [--dry-run]
etabli image install IMAGE.sif | upgrade IMAGE.sif | list | rollback LABEL rN
etabli native init [--label NAME] [--modules auto|own|INIT] [--force]
etabli catalogue
etabli compiler add NAME VERSION [--no-libs] [--label L] [--on-failure M] [--resume] [-v]
etabli libs install NAME/VERSION... [--only LIB,...] [--label L] [--on-failure M] [--resume] [-v]
etabli status [--label L]
etabli debug COMPONENT [--label L] [--xterm]
etabli modules refresh [--label L]
etabli host-module [-o PATH] [--print]
etabli shell | exec [--label L] [--revision rN] [--bind SRC[:DEST[:ro]]]... [--print] ...
```

`etabli <command> --help` describes each option.

## 9. Without a container (native labels)

A **native label** is a label without an image: its compilers and libraries are built on the host system and used there. Everything
else is the same: catalogue, recipes, layout below `<root>/<label>`, modulefiles, `compiler add`, `libs install`, `status`, `debug`,
`shell`, `exec`. Image labels and native labels can live side by side below one root.

```
etabli native init                        # -> <root>/rhel-8.10-native (name from /etc/os-release; or --label NAME)
etabli compiler add nvhpc 26.11 --label rhel-8.10-native
etabli compiler add rocm 24.3.0 --label rhel-8.10-native
etabli status
```

With only one label below the root, `--label` can be left out; otherwise give it, or set `[run] label` or `ETABLI_LABEL`.

**What the host needs.** Everything the image provides to the recipes: gcc, g++, gfortran, make, cmake, perl, python3, tar, gzip,
bzip2, xz, m4, patch, pkg-config, and the development files of numactl, rdma-core (InfiniBand verbs, for UCX) and zlib. `native init`
lists the commands it does not find. The compilers set their own requirements on the system: glibc and gcc versions for NVHPC and
ROCm (Red Hat 8 is enough for both), and the host's gcc is the one UCX and the core libraries are built with.

**Builds** run on the host in a clean environment: `PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin`, `HOME`, `USER`
and the build variables, nothing else from the admin's session (no loaded modules, no `LD_LIBRARY_PATH`). OpenMPI uses the system's PMIx
when there is one (`pkg-config pmix`), else its own.

**The host's gcc.** The clang-based drivers (Intel `icx`/`icpx`, ROCm `amdclang`/`amdclang++`) take by themselves the newest
`/usr/lib/gcc/<triple>/<N>`, which may hold only a gcc runtime without C++ headers (sxalgo1: gcc 14 runtime, gcc 13 compiler), and then
fail with `C++ header location not resolved`. `native init` records the directory of the host's gcc (`gcc_install_dir` in
`native.json`), and the Intel and ROCm recipes add `--gcc-install-dir=` to the drivers' configuration files (`icx.cfg`, `icpx.cfg`,
ROCm's `clang*.cfg`): the compilers use the gcc UCX and the core libraries were built with, also when called by `mpicc`.

**The module command.** etabli's modulefiles need Lmod or Environment Modules 4 or newer. `native init` chooses (`--modules`):

* `auto` (default): the host's module command if it is one of those (found from `LMOD_PKG`, `MODULESHOME` or the usual places, and
  checked in a clean environment); otherwise `own`;
* `own`: Environment Modules (5.7.0, catalogue entry `[modules 5.7.0]`), built by etabli into `<label>/tools/modules/5.7.0`; it then
  replaces the host's module command in `etabli shell` and `etabli exec` (the host's, if any, is Environment Modules 3.2 or broken);
* the path of the bash init script of a module command.

The choice is written in `<label>/native.json`, with the system's name, glibc and gcc; `etabli status` shows it.
`native init --force` chooses again (installed components are kept; run `etabli modules refresh` afterwards).

The modulefiles are written for Environment Modules 5, and adapted when written for a native label: `source-sh` (Intel, MKL), which
Environment Modules < 4.6 (Red Hat 8 has 4.5) and Lmod do not have, is replaced by the changes the script makes on this host;
with Lmod, `prereq` of a library becomes `depends-on` (Lmod does not load a prereq; with `depends-on`, `module load openmpi` loads
`ucx`, as Environment Modules 5 does with `prereq`; `prereq nvhpc`, any version of the compiler, stays: with `depends-on nvhpc`,
Lmod 8.6 says at each load that `nvhpc` is not loaded, although it is), `prepend-path --duplicates` a plain `prepend-path`, and `source` of a modulefile (NVHPC's
own, which loads HPC-X with `module use` then `module load hpcx`) the changes loading it makes on this host. Lmod with
`LMOD_CACHED_LOADS=yes` (ECMWF) looks the modules up in its cache, which does not know a directory added during a load: `module
load hpcx` fails there ("exist but cannot be loaded as requested").

**Users** of a native label do not need etabli: with the host's module command,

```
module use <root>/<label>/modulefiles/core
module load nvhpc/26.11
```

or, on a host without a usable module command, `source <root>/<label>/tools/modules/5.7.0/init/bash` first. `etabli shell --label
<label>` and `etabli exec --label <label> -- CMD` do this for them, and by default hide the host's modules (`[run] host_modules =
hide`): the modules the host loaded (at login, by `/etc/profile.d` or the user's profile) are unloaded (`module --force purge`)
and every directory of the host's `MODULEPATH` is removed (`module unuse`), so that `module avail` shows only the label's modules
and builds and runs do not get the host's compilers or settings (ECMWF's `prgenv/gnu` sets `OMPI_FC=gfortran`, and then
`mpif90` of NVHPC calls gfortran). `host_modules = keep` keeps them, as on the host; a user can also get a host directory back with
`module use <dir>` (in `~/<label>/.bashrc` for every shell).

**A container on the host's system** (`[run] home = label`, the default, and a runtime of `[run] host_runtime`, by default
`apptainer singularity`: the first one found, a command in `PATH` or a full path; SingularityCE needs user namespaces, or its
setuid install): a native label is then handled as an image label. `etabli shell`/`exec` and the build steps run in a container
whose system is the host's, and whose home is the label's, as for images, the rest of the user's home hidden.
Apptainer and SingularityCE refuse `/` as a container, so `etabli native init` builds a skeleton of the host's root,
`<root>/<label>/host-root/host-root-<layout>.sif` (an empty directory per directory of `/`, its links, a real `/home`; 1 KB), and
etabli binds the host's directories on it (`/usr`, `/etc`, `/opt`, `/var`...). A node whose root differs gets its own skeleton, in
the label if it is writable, otherwise in `~/<label>/.etabli`. The container is the host, except for the home: modules, Slurm
(`srun`, `mpirun` across nodes), the GPUs and their libraries work as on the host. The home is bound at `$HOME` and at its real path (at ECMWF, `/home` is a link into `/etc/ecmwf/nfs`), before
what is bound in it. Each `etabli exec` costs about 2.5 s on the ECMWF login nodes.

**Without either** (or with `home = host`), etabli warns, and the steps and commands run on the host itself, in a clean
environment for the builds, the whole home visible; `--bind` is refused.

Tested at ECMWF (Apptainer 1.4.5, setuid; user namespaces are disabled there): the home is the label's by every path (`/home/sor`,
`/ec/home/sor`, the real path), `.ssh` is kept; modules and a 2-rank MPI program on a login node; on 2 A100s, an OpenACC program with
CUDA-aware MPI, started by `mpirun` in one container and by `srun` (one container per rank); a fresh label (`native init`, `libs
install ucx/1.17.0`, every step in Apptainer); the fallback without Apptainer.

Tested on a laptop with SingularityCE 4.1.1 (user namespaces): the same container, 0.8 s per start.

**Tested** on sxalgo1 (Ubuntu 24.04, no module command: Environment Modules built by etabli): Intel, ROCm, NVHPC, their libraries,
MKL. On the ECMWF Atos HPC (Red Hat 8.10, Lmod 8.6.8): NVHPC and its libraries, an MPI + NetCDF program, an OpenACC build. **Not
tested yet**: Environment Modules 4.5, runs on GPUs, runs across nodes.
