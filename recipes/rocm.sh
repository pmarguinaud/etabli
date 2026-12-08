# ROCm (TheRock / AFAR build with amdflang): a relocatable tarball

ETABLI_STEPS="install check"

step_install ()
{
  mkdir -p "$PREFIX"
  tar -xf "$TARBALL" -C "$PREFIX" --strip-components=1
}

step_check ()
{
  module load "$ETABLI_NAME/$ETABLI_VERSION"
  etabli_hello
  amdflang --version
  amdclang -o hello-c hello.c && ./hello-c
  amdflang -o hello-f hello.f90 && ./hello-f
}
