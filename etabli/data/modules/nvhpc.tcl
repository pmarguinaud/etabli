set prefix @PREFIX@
set sdk    $prefix/Linux_x86_64/@VERSION@

# The SDK's own modulefile: compilers, CUDA, math libraries, HPC-X (OpenMPI + UCX)
source $prefix/modulefiles/nvhpc/@VERSION@

# V100 (sm_70) needs CUDA 12: CUDA 13 no longer supports Volta. The compilers take the default CUDA from
# NVHPC_DEFAULT_CUDA; the SDK's unversioned cuda/ and math_libs/ links point to its newest CUDA, so the
# @CUDA@ directories go first.
setenv       NVHPC_DEFAULT_CUDA @CUDA@
prepend-path PATH               $sdk/cuda/@CUDA@/bin
prepend-path LD_LIBRARY_PATH    $sdk/cuda/@CUDA@/lib64
prepend-path LD_LIBRARY_PATH    $sdk/math_libs/@CUDA@/lib64
prepend-path CPATH              $sdk/math_libs/@CUDA@/include
setenv       CUDA_HOME          $sdk/cuda/@CUDA@

# nvc/nvfortran add rpaths to their own runtime; not to the math libraries
append-path --delim " " ETABLI_LDFLAGS -Wl,-rpath,$sdk/math_libs/@CUDA@/lib64
