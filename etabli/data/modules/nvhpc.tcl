set prefix @PREFIX@

# The SDK's own modulefile: compilers, CUDA, math libraries, HPC-X (OpenMPI + UCX)
source $prefix/modulefiles/nvhpc/@VERSION@

# V100 (sm_70) needs CUDA 12: CUDA 13 no longer supports Volta
setenv NVHPC_DEFAULT_CUDA @CUDA@
