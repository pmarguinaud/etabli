# The standalone MKL installer also installs what MKL needs (TBB, Intel OpenMP runtime), and Intel MPI: setvars.sh sets
# them all, except Intel MPI (etabli-setvars.cfg, written by the recipe), which would hide OpenMPI's mpirun
source-sh bash @PREFIX@/setvars.sh --config=@PREFIX@/etabli-setvars.cfg

append-path --delim " " ETABLI_LDFLAGS -Wl,-rpath,@PREFIX@/mkl/latest/lib
append-path --delim " " ETABLI_LDFLAGS -Wl,-rpath,@PREFIX@/compiler/latest/lib
