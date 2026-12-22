# etabli: user's guide

The compilers (NVHPC, ROCm, Intel) and their libraries are installed for, and run inside, a container image: a fixed Ubuntu system,
the same on every machine. You never call Singularity yourself: `etabli` starts the image with the right directories and options.

```
module load etabli
etabli shell                         # an interactive shell in the image
etabli exec <command> [args...]      # one command in the image (scripts, jobs)
```

## 1. Interactive work

```
$ etabli shell
[etabli ubuntu-26.04-20260610 r2] ~$ module avail
[etabli ubuntu-26.04-20260610 r2] ~$ module load rocm/24.3.0 openmpi hdf5 netcdf-c netcdf-fortran
[etabli ubuntu-26.04-20260610 r2] ~$ mpifort -o prog prog.F90 $(nf-config --fflags) $(nf-config --flibs) $ETABLI_LDFLAGS
[etabli ubuntu-26.04-20260610 r2] ~$ exit
```

The prompt shows the image: its label and revision.

### Modules

The modules form a hierarchy. At first only compilers and compiler-independent libraries are visible. Loading a compiler makes its
libraries visible (run `module avail` again):

| compiler | MPI | other libraries |
|---|---|---|
| `nvhpc/26.9` | HPC-X, part of the `nvhpc` module | `hdf5/1.14.6`, `netcdf-c/4.9.3`, `netcdf-fortran/4.6.2` |
| `rocm/24.3.0` | `openmpi/5.0.7` (loads `ucx`) | same |
| `intel/2026.1` | `openmpi/5.0.7` (loads `ucx`) | same |
| any | | `mkl/2026.0` |

* Library modules load what they need: `module load netcdf-fortran` also loads `netcdf-c` and `hdf5`.
* Compilers conflict with each other: `module purge` before switching.
* Each library module sets `<NAME>_ROOT` (e.g. `HDF5_ROOT`, `NETCDF_C_ROOT`), `PATH`, `LD_LIBRARY_PATH`, `PKG_CONFIG_PATH` and
  `CMAKE_PREFIX_PATH`, so CMake's `find_package`, `pkg-config`, `nc-config`/`nf-config` and `h5fc` find them. Except `ucx`:
  UCX takes every `UCX_*` variable for one of its settings, and warns at each run about those it does not know; its prefix is
  `pkg-config --variable=prefix ucx`.
* Compiler modules set `CC`, `CXX`, `FC`.
* `ETABLI_LDFLAGS` collects `-Wl,-rpath,<dir>` for every loaded module: add it to your link flags so that your programs run
  without the modules (section 2).

### GPUs (NVHPC)

The GPUs on Belenos and Taranis are V100s (`cc70`). CUDA 13 no longer supports them, so the `nvhpc` module makes CUDA 12.9 the
default (`NVHPC_DEFAULT_CUDA=12.9`), and its `nvcc` (also CMake's, `CUDACXX`), `CUDA_HOME` and math libraries (cuBLAS,
cuFFT...) are those of CUDA 12.9:

```
nvfortran -acc -gpu=cc70 ...          # = -gpu=cc70,cuda12.9
```

Do not set `NVHPC_CUDA_HOME`: with it, the compilers no longer find the SDK's math libraries (`-lcublas`, `-cudalib=cublas` fail).

`nvcc` of CUDA 12.9 does not accept the image's default gcc (15): the module sets `NVCC_CCBIN=g++-14`, the host compiler
`nvcc` uses when it has no `-ccbin`. CMake takes it too (CUDA compiler "with host compiler GNU 14"); `-ccbin`,
`-DCMAKE_CUDA_HOST_COMPILER` or `CUDAHOSTCXX` choose another one. `nvfortran -cuda` and `nvc++ -cuda` do not use it.

On the V100, give `nvcc` the architecture (`-arch=sm_70`): without it, the driver of Belenos (550, CUDA 12.4) must compile the
program's PTX at run time and refuses it (`the provided PTX was compiled with an unsupported toolchain`).

`nvhpc/26.11-cuda12.9` is another name of `nvhpc/26.11`, the same on every machine: scripts that name the CUDA they want can use it.

The SDK has two MPI libraries for CUDA 12.9, HPC-X 2.50 (Open MPI 5.0) and HPC-X 2.20 (Open MPI 4.1):

| module | CUDA | HPC-X (Open MPI) |
|---|---|---|
| `nvhpc/26.11` = `nvhpc/26.11-cuda12.9` = `nvhpc/26.11-cuda12.9-hpcx2.50` | 12.9 | 2.50 (5.0) |
| `nvhpc/26.11-cuda12.9-hpcx2.20` | 12.9 | 2.20 (4.1) |
| `nvhpc/26.11-cuda13.4` = `nvhpc/26.11-cuda13.4-hpcx2.50` | 13.4 | 2.50 (5.0) |

They share the same HDF5 and NetCDF (serial: they use neither MPI nor CUDA); `module load nvhpc` loads `nvhpc/26.11`.

For newer GPUs (A100 `cc80`, H100 `cc90`), the same SDK has CUDA 13: load `nvhpc/26.11-cuda13.4` instead of `nvhpc/26.11`. Everything
is then CUDA 13: the compilers' default (`NVHPC_DEFAULT_CUDA=13.4`), `nvcc`, `CUDA_HOME`, MPI (HPC-X), NCCL, NVSHMEM and the math
libraries (HDF5 and NetCDF are the same). The two modules conflict: `module switch nvhpc/26.11 nvhpc/26.11-cuda13.4` (or
`module purge` first). CUDA 13 does not run on V100s.

On a GPU node, `etabli` detects the GPUs and makes them visible in the image.

### Files

Inside the image you see:

* **your home for this image**, `~/<label>` on the host (next section), and the current directory, unless it is in the hidden part
  of your home;
* `/scratch`, and the install tree (read-only);
* the directory `$TMPDIR` of the job, if it is set (unless it is in the hidden part of your home);
* any other directory you ask for: `etabli shell --bind /some/dir` (repeatable; `SRC:DEST` or `SRC:DEST:ro` also work), or
  `export ETABLI_BINDS=/dir1,/dir2:/mnt/dir2:ro` (also used by `etabli exec`, and so by jobs).

Everything else on the host (its `/usr`, its modules, its compilers) is **not** visible: the image has its own system.

### Your home in the image

Each image has its own directory in your home, kept apart from the rest: **`~/<label>`** on the host, for example
`~/ubuntu-26.04-20260610` (created the first time you use the image). In the container, `$HOME` keeps its value, and shows only:

| in the container | on the host |
|---|---|
| `~/<label>`, at its usual path, all of it | `~/<label>` |
| `~/.bashrc`, `~/.cache`, `~/.local`..., every dotfile of `~/<label>` | `~/<label>/.bashrc`, `~/<label>/.cache`... |
| `~/.ssh`, `~/.gitconfig`, `~/.netrc`, `~/.Xauthority` (when they exist) | your own (unless `~/<label>` has its own) |
| the rest of your home | hidden |

So the host's dotfiles do not disturb the image (a `~/.local` or a `~/.bashrc` written for the host system), and what the image
writes in your home (`pip install --user`, caches, history) ends up in `~/<label>`. A path under `~/<label>` is the same on the host
and in the container: work there, or outside your home (`/scratch`).

* A dotfile that a program creates in the container's home is kept in `~/<label>/.etabli/home`. A directory (a first `~/.cache`)
  is moved into `~/<label>` at the next start, to be shown from there. A single file (`~/.viminfo`, `~/.bash_history`,
  `~/.lesshst`) stays in `~/<label>/.etabli/home`: these are saved by renaming a new copy, which works there and would not on a
  file mounted on its own (below). Releases before this one moved them into `~/<label>` as well: if vim says "E886: Can't
  rename viminfo file", move them back, on the host: `mv ~/<label>/.viminfo ~/<label>/.etabli/home/`.
* A dotfile that is a single file (`~/.bashrc`, `~/.gitconfig`) is mounted on its own. Changing it in place works (appending,
  `>`, vim); replacing or deleting it fails with "Device or resource busy": `sed -i ~/.bashrc`, `git config --global` (on
  `~/.gitconfig`), editors that save by renaming a new copy. Inside a dotfile that is a directory (`~/.config`, `~/.cache`,
  `~/.ssh`), everything works. Two habits avoid the problem:
  * change such a file through the label's path, where it is an ordinary file: `sed -i ... ~/<label>/.bashrc`, or on the host;
  * for git, use `~/.config/git/config` instead of `~/.gitconfig` (git reads both, since 1.7.12): it is in a directory, so
    `git config --global` works. Move it on the host, and remove `~/.gitconfig`: as long as it exists, `git config --global`
    writes there. Both are kept in the container (`home_keep`), unless `~/<label>` has its own.
* To keep other entries of your home, list them, one per line, in `~/<label>/.etabli-keep` (for example `src` or `bin`).
* Started from a hidden directory, `etabli shell` and `etabli exec` start in `$HOME` instead, with a warning.
* `~/<label>/.etabli` is etabli's: the container's home (`home`, with empty mount points) and, for a native label, maybe a
  skeleton of the host.
* Your administrators may turn this off (`[run] home = host` in the site file): then the container sees your whole home.
* Without an image (a *native* label, as at ECMWF), the same applies: `etabli shell` and `exec` run the host's system in Apptainer
  or SingularityCE (without either, they run on the host, your whole home visible, with a warning).
  Each `etabli exec` takes a couple of seconds more.
* On a native label, `module avail` shows only etabli's modules: the host's modules are unloaded and hidden in `etabli shell`
  and `exec`. To use one of the host's, add its directory: `module use <dir>` (in `~/<label>/.bashrc` for every shell).

### Personal settings

**`~/.bashrc` of the image** (`~/<label>/.bashrc` on the host) is read by `etabli shell`, after the `module` command is set up, and
by `etabli exec`, so in jobs too: aliases, the editing mode, modules to load every time, and so on. etabli writes a commented one
the first time. Keep it quiet: no output.

```
# ~/<label>/.bashrc
set -o vi
module load nvhpc/26.9 hdf5 netcdf-fortran
```

(With `[run] home = host`, `etabli shell` reads `~/.etabli/bashrc` instead, and not the host's `~/.bashrc`.)

## 2. Scripts and jobs

`etabli exec` runs one command in the image. Every `bash` it starts already has the `module` command and the modules of the image, so
scripts work as they do in `etabli shell`:

```
etabli exec make -j 16
etabli exec bash build.sh                    # build.sh can call module load ...
etabli exec bash -c 'module load intel/2026.1 openmpi; mpifort -o hello hello.f90'
```

Programs built in the image must also **run in the image**. To run them without loading the modules first, link them with
`$ETABLI_LDFLAGS` (rpaths to the libraries of the loaded modules, including the compiler's runtime). Otherwise, load the modules
in the job:

```
srun --mpi=pmix etabli exec bash -c 'module load intel/2026.1 openmpi netcdf-fortran; ./prog'
```

The installed libraries themselves have rpaths to the libraries they depend on (netcdf-fortran → netcdf-c → hdf5), and the MPI compiler
wrappers add the MPI library's rpath. Your program only needs `$ETABLI_LDFLAGS` for the rest.

**MPI programs built with NVHPC: load the `nvhpc` module in the job**, rpaths are not enough. HPC-X finds its plugins through
`OPAL_PREFIX`, which the module sets; without it, the program runs, but over TCP instead of InfiniBand, with no message (Belenos, two
nodes: 2.5 GB/s and 25 µs instead of 12.3 GB/s and 1.2 µs):

```
srun --mpi=pmix etabli exec bash -c 'module load nvhpc/26.11; ./prog'
```

A typical job:

```
#!/bin/bash
#SBATCH --nodes=8 --ntasks-per-node=16 --time=01:00:00
srun --mpi=pmix etabli exec bash -c 'module load nvhpc/26.11; ./MASTERODB'
```

* `srun --mpi=pmix` starts each rank in the image. With OpenMPI (ROCm, Intel) or HPC-X (NVHPC), the ranks use InfiniBand through UCX.
* `ETABLI_BINDS` set in the job script reaches every rank (Slurm passes the environment by default).
* GPU partition: GPUs are detected on each node; nothing to add.
* With **mpiauto**: set `container-exec` to `etabli exec` (example in `mpiauto.etabli.conf`, next to this file).

### Which image

`etabli shell` and `etabli exec` use the **current** revision of the image. The administrators may upgrade it, but only by **adding**
packages, so your binaries keep working. A job uses the image that was current when it started.

* `etabli image list` shows the installed labels and revisions;
* `--revision r1` uses another revision, and `--label LABEL` another label (also `ETABLI_LABEL=...`, e.g. in a job);
* `etabli exec --print <command>` shows the full container command, to report a problem or to run it by hand.

## 3. Questions

| question | answer |
|---|---|
| `module: command not found` in a script | the script runs with `sh`: use `bash script.sh` or a `#!/bin/bash` line |
| a host directory is missing in the image | `--bind DIR` or `ETABLI_BINDS=DIR` |
| `error while loading shared libraries` under `etabli exec` | link with `$ETABLI_LDFLAGS`, or `module load` before running |
| `error while loading shared libraries` outside `etabli exec` | binaries built in the image only run in the image |
| my host aliases and settings are gone | put them in `~/<label>/.bashrc` |
| a directory of my home is missing in the image | list it in `~/<label>/.etabli-keep` |
| `$HOME/...` in my job script points to the wrong place | in the image, `$HOME` is `~/<label>` on the host: use the full path |
| a library or a version is missing | ask the administrators: most new versions can be installed without a new etabli release |
