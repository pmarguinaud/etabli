# ROCm (TheRock / AFAR build with amdflang): a relocatable tarball

ETABLI_STEPS="install check"

step_install ()
{
  mkdir -p "$PREFIX"
  tar -xf "$TARBALL" -C "$PREFIX" --strip-components=1
  # the configuration files of every driver (clang, clang++, flang...) include rocm.cfg
  etabli_pin_gcc "$PREFIX"/lib/llvm/bin/rocm.cfg
}

step_check ()
{
  module load "$ETABLI_NAME/$ETABLI_VERSION"
  etabli_hello
  amdflang --version
  amdclang -o hello-c hello.c && ./hello-c
  printf '#include <iostream>\nint main () { std::cout << "hello from C++" << std::endl; }\n' > hello.cpp
  amdclang++ -o hello-cpp hello.cpp && ./hello-cpp
  amdflang -o hello-f hello.f90 && ./hello-f
}
