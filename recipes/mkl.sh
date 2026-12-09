# Intel oneMKL, standalone installer

ETABLI_STEPS="install check"

step_install ()
{
  mkdir -p "$BUILD/home"
  HOME="$BUILD/home" \
  sh "$TARBALL" -a --cli --silent --eula accept --action install \
     --components all --install-dir "$PREFIX"
  # for setvars.sh --config (the mkl modulefile): not Intel MPI, installed as a dependency
  echo mpi=exclude > "$PREFIX/etabli-setvars.cfg"
}

step_check ()
{
  module load "$ETABLI_NAME/$ETABLI_VERSION"
  test -n "$MKLROOT"
  ls "$MKLROOT"/lib/libmkl_core.so
  if [ -n "$I_MPI_ROOT" ] || [ "$(dirname "$(command -v mpirun 2> /dev/null)")" = "$PREFIX/mpi/latest/bin" ]
  then
    echo "the mkl module exposes Intel MPI (I_MPI_ROOT=$I_MPI_ROOT)" >&2
    return 1
  fi
}
