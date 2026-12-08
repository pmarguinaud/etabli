# The standalone MKL installer also installs what MKL needs (TBB, Intel OpenMP runtime): setvars.sh sets them all
source-sh bash @PREFIX@/setvars.sh

append-path --delim " " ETABLI_LDFLAGS -Wl,-rpath,@PREFIX@/mkl/latest/lib
append-path --delim " " ETABLI_LDFLAGS -Wl,-rpath,@PREFIX@/compiler/latest/lib
