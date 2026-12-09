# Intel oneAPI compilers (icx, icpx, ifx) from the oneAPI toolkit installer, restricted to the components
# of the catalogue entry (no MKL, no Intel MPI)

ETABLI_STEPS="install check"

step_install ()
{
  # the installer extracts itself and keeps its database in $HOME: both go to the build directory
  mkdir -p "$BUILD/home"
  HOME="$BUILD/home" \
  sh "$TARBALL" -a --cli --silent --eula accept --action install \
     --components "$ETABLI_COMPONENTS" --install-dir "$PREFIX"
  etabli_pin_gcc "$PREFIX"/compiler/latest/bin/icx.cfg "$PREFIX"/compiler/latest/bin/icpx.cfg
}

step_check ()
{
  module load "$ETABLI_NAME/$ETABLI_VERSION"
  etabli_hello
  ifx --version
  icx -o hello-c hello.c && ./hello-c
  printf '#include <iostream>\nint main () { std::cout << "hello from C++" << std::endl; }\n' > hello.cpp
  icpx -o hello-cpp hello.cpp && ./hello-cpp
  ifx -o hello-f hello.f90 && ./hello-f
  # The installer adds MKL, Intel MPI, IPP... as dependencies of the compilers, whatever the components:
  # they stay in $PREFIX, but the intel module must not expose them (MKL is the mkl module, MPI is openmpi)
  if [ -n "$MKLROOT" ] || [ -n "$I_MPI_ROOT" ] || type mpiicx > /dev/null 2>&1
  then
    echo "the intel module exposes MKL or Intel MPI (MKLROOT=$MKLROOT I_MPI_ROOT=$I_MPI_ROOT)" >&2
    return 1
  fi
}
