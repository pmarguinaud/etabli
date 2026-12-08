set prefix @PREFIX@

# Compilers only: MKL is its own module (mkl), MPI is OpenMPI (openmpi)
source-sh bash $prefix/compiler/latest/env/vars.sh

setenv CC  icx
setenv CXX icpx
setenv FC  ifx
setenv F90 ifx
setenv F77 ifx
setenv CPP cpp
