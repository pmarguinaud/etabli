# Intel oneMKL, standalone installer

ETABLI_STEPS="install check"

step_install ()
{
  mkdir -p "$BUILD/home"
  HOME="$BUILD/home" \
  sh "$TARBALL" -a --cli --silent --eula accept --action install \
     --components all --install-dir "$PREFIX"
}

step_check ()
{
  module load "$ETABLI_NAME/$ETABLI_VERSION"
  test -n "$MKLROOT"
  ls "$MKLROOT"/lib/libmkl_core.so
}
