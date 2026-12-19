set prefix @PREFIX@
set sdk    $prefix/Linux_x86_64/@VERSION@

# One of the SDK's own modulefiles (catalogue: sdk_module). nvhpc-hpcx-cuda12: compilers, and CUDA, math libraries,
# NCCL, NVSHMEM and HPC-X (OpenMPI + UCX) of CUDA 12. V100 (sm_70) is not supported by CUDA 13, the SDK's newest,
# which its plain nvhpc modulefile uses; the variant nvhpc/<version>-cuda13 uses nvhpc-hpcx-cuda13.
source $prefix/modulefiles/@SDK_MODULE@/@VERSION@

# default CUDA of the compilers (-gpu=cudaXX.Y)
setenv NVHPC_DEFAULT_CUDA @CUDA@
setenv CUDA_HOME          $sdk/cuda/@CUDA@
# compilers/bin has an nvcc wrapper that ignores NVHPC_DEFAULT_CUDA and takes the newest CUDA, and CMake finds it next to
# nvc++ whatever PATH says: CUDACXX gives CMake the nvcc of this CUDA. (Not NVHPC_CUDA_HOME, which the wrapper follows:
# with it the compilers no longer link the SDK's math libraries, math_libs/<cuda>: -lcublas, -cudalib=cublas fail.)
setenv CUDACXX            $sdk/cuda/@CUDA@/bin/nvcc
# the SDK module has cuda/@CUDA@/bin in PATH after compilers/bin: --duplicates puts it again in front
prepend-path --duplicates PATH $sdk/cuda/@CUDA@/bin

# nvc/nvfortran and the MPI wrappers add rpaths to their own runtime; not to the math libraries
append-path --delim " " ETABLI_LDFLAGS -Wl,-rpath,$sdk/math_libs/@CUDA@/lib64
