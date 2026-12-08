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
}
