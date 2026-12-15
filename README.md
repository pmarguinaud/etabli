# etabli

![etabli: compiler and library stacks for HPC machines](doc/images/etabli-social.png)

*établi*: a workbench. Compiler and library stacks for HPC machines, in container images or on the host.

`etabli` installs container images, compilers (NVHPC, ROCm, Intel oneAPI) and the libraries
that go with them (UCX, OpenMPI, HDF5, NetCDF, MKL) in a tree configured per machine.
Users run their builds and jobs inside the image with `etabli shell` and `etabli exec`.
Where the host system is recent enough, the same stacks can be built and used without a container (`etabli native init`).

Status: in development, rehearsed on a test machine. Guides: [doc/ADMIN.md](doc/ADMIN.md) (installing),
[doc/USER.md](doc/USER.md) (using), [doc/design.md](doc/design.md) (design and decisions).

## Requirements

* Python 3.6 or newer (standard library only);
* Singularity CE or Apptainer; `--fakeroot` only on the machine that builds images;
* or, for native labels (no container): the host's compilers and build tools, and Lmod or Environment Modules >= 4
  (else etabli builds Environment Modules).

## Quick start

```
export PATH=/path/to/etabli/bin:$PATH
etabli config                                   # which site, which paths

# on the machine that builds images
etabli --site laptop image build                # -> ./ubuntu-26.04-20260610-r1.sif
etabli --site laptop image build --from ubuntu-26.04-20260610-r1.sif   # r2: packages added to image/packages.list

# on the target machine
etabli image install ubuntu-26.04-20260610-r1.sif
etabli image upgrade ubuntu-26.04-20260610-r2.sif    # refused unless r2 only adds packages to r1
etabli image list
etabli image rollback ubuntu-26.04-20260610 r1

etabli catalogue                                # compilers and libraries that can be installed
etabli compiler add rocm 24.3.0                 # compiler + its libraries + modulefiles, built in the image
etabli libs install mkl/2026.0                  # a compiler-independent library
etabli status                                   # installed, partial, failed
etabli debug rocm-24.3.0/hdf5/1.14.6            # shell on a failed build, in its environment
etabli host-module                              # modulefile putting etabli in PATH on the host

etabli shell                                    # interactive shell in the current image
etabli exec ./a.out                             # one command; srun --mpi=pmix ... etabli exec ./a.out
etabli exec --print ./a.out                     # show the runtime command
```

## Configuration

`etc/sites/default.ini`, then the site file `etc/sites/<site>.ini` (chosen with `--site`,
`ETABLI_SITE`, or the host name patterns in `[site] hosts`), then the files listed in `ETABLI_CONFIG`
(colon-separated, for personal settings). Values may use `${option}`, `${section:option}` and `${env:NAME}`.

Extra directories for `shell`/`exec`: `--bind SRC[:DEST[:ro]]` (repeatable) or
`ETABLI_BINDS=dir1,src2:dest2:ro`.

## Layout

```
bin/etabli            entry point
etabli/               Python package
image/                base.ini (r1), packages.list (append-only), %post scripts
etc/sites/            site configurations
etc/catalogue.ini     compiler and library versions: URL templates, pinned sha256, libraries
recipes/              one bash recipe per component (steps: extract configure build install check)
doc/                  guides, design, mpiauto example
tests/                python3 -m unittest discover -s tests
```

See `doc/` for the design.
