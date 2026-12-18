# NVIDIA HPC SDK: compilers, CUDA, math libraries, HPC-X (OpenMPI + UCX)

ETABLI_STEPS="extract install check"

step_install ()
{
  cd "$SRC"
  NVHPC_SILENT=true \
  NVHPC_INSTALL_DIR="$PREFIX" \
  NVHPC_INSTALL_TYPE=single \
  ./install
  # the extracted SDK is as large as the installed one
  rm -rf "$SRC"
  # CUDA 12 math headers vs glibc >= 2.41 (sinpi, cospi, rsqrt): see cuda-glibc-math.pl;
  # headers that already have NVIDIA's fix (CUDA 13) are left alone
  local inc
  for inc in "$PREFIX"/Linux_*/"$ETABLI_VERSION"/cuda/*/targets/*/include
  do
    [ -f "$inc/crt/math_functions.h" ] || continue
    perl "$ETABLI_CODE/recipes/cuda-glibc-math.pl" "$inc"
  done
}

# nvcc of the module's CUDA, with a host compiler it accepts: g++, or else the newest g++-N of the
# system (CUDA 12 refuses gcc > 14). Without any, nvcc is unusable but the rest of the SDK is fine:
# a warning, not a failure. Any other error (the math headers, for instance) is a failure.
nvcc_check ()
{
  cat > sinpi.cu << 'EOC'
#include <cstdio>
#include <cmath>
__global__ void k (double * x, float * y)
{
  int i = threadIdx.x;
  x[i] = sinpi (x[i]) + cospi (x[i]) + rsqrt (x[i]);
  y[i] = sinpif (y[i]) + cospif (y[i]) + rsqrtf (y[i]);
}
int main () { printf ("%g\n", sinpi (0.5) + rsqrt (4.0)); return 0; }
EOC
  local cxx
  for cxx in g++ $( { compgen -c g++- | grep -E '^g\+\+-[0-9]+$' | sort -t- -k2 -n -r -u; } || true)
  do
    if nvcc -ccbin "$cxx" -arch=sm_70 -Wno-deprecated-gpu-targets -o hello-cu sinpi.cu 2> nvcc.err
    then
      echo "nvcc: host compiler $cxx"
      ./hello-cu
      return 0
    fi
    if ! grep -q 'unsupported GNU version' nvcc.err
    then
      cat nvcc.err >&2
      return 1
    fi
  done
  cat nvcc.err >&2
  echo "WARNING: nvcc $(nvcc --version | grep -o 'release [0-9.]*') accepts none of the host compilers of the system; install an older g++ to use it" >&2
}

step_check ()
{
  module load "$ETABLI_NAME/$ETABLI_VERSION"
  etabli_hello
  nvfortran --version
  nvc -o hello-c hello.c && ./hello-c
  nvfortran -o hello-f hello.f90 && ./hello-f
  # OpenACC for V100, with the default CUDA of the module
  # (the output is captured first: with pipefail, grep -q would make nvfortran die of SIGPIPE)
  local dry
  dry=$(nvfortran -acc -gpu=cc70 -o hello-acc hello.f90 -dryrun 2>&1)
  if ! grep -q "cuda/$ETABLI_CUDA" <<< "$dry"
  then
    echo "the default CUDA is not $ETABLI_CUDA" >&2
    return 1
  fi
  nvfortran -acc -gpu=cc70 -o hello-acc hello.f90
  mpif90 -o hello-mpi hello.f90
  nvcc_check
}
