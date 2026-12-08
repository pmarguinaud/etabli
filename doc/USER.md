# etabli: user's guide

The compilers and libraries are installed for, and run inside, a container image. `etabli` starts the image for you.

```
module load etabli
etabli shell                      # interactive shell in the image
etabli exec <command> [args...]   # one command in the image (scripts, jobs)
```

## Interactive work

```
$ etabli shell
[etabli ubuntu-26.04-20260610 r2] ~$ module avail
[etabli ubuntu-26.04-20260610 r2] ~$ module load rocm/24.3.0 openmpi hdf5 netcdf-c netcdf-fortran mkl
[etabli ubuntu-26.04-20260610 r2] ~$ amdflang ...
```

Compilers are in the first level of modules; once one is loaded, its libraries appear (`module avail` again):

| compiler | MPI | libraries |
|---|---|---|
| `nvhpc/26.9` | HPC-X, in the SDK (the `nvhpc` module) | `hdf5`, `netcdf-c`, `netcdf-fortran` |
| `rocm/24.3.0` | `openmpi/5.0.7` (+ `ucx`) | `hdf5`, `netcdf-c`, `netcdf-fortran` |
| `intel/2026.1` | `openmpi/5.0.7` (+ `ucx`) | `hdf5`, `netcdf-c`, `netcdf-fortran` |

`mkl/2026.0` goes with any compiler. NVHPC uses CUDA 12.9 by default (`NVHPC_DEFAULT_CUDA`): the V100 GPUs (`cc70`) are not
supported by CUDA 13.

Inside the image you have your home directory, the current directory, `/scratch` and the install tree (read-only). The host's
`~/.bashrc` is not read (it is written for the host system); put settings for etabli shells in `~/.etabli/bashrc`.
Other directories: `etabli shell --bind /some/dir` or `export ETABLI_BINDS=/dir1,/dir2:/mnt:ro`.

The libraries are linked with rpaths, so programs run without the modules loaded, but they must run **inside the image**.

## Jobs

`etabli exec` runs one command in the image; every `bash` it starts already has the `module` command:

```
#SBATCH ...
srun --mpi=pmix etabli exec ./MASTERODB
srun --mpi=pmix etabli exec bash -c 'module load rocm/24.3.0 openmpi; ./a.out'
```

GPU nodes are detected (`/dev/nvidia0`), and the GPUs are then visible in the image.

With mpiauto, set `container-exec` to `etabli exec` (example: `doc/mpiauto.etabli.conf`).

`etabli exec --print <command>` shows the container command it runs. `--label` and `--revision rN` select another installed image
than the current one (`etabli image list`).
