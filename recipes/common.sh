# Sourced before every recipe, inside the image, after .etabli/env.sh.
#
# A recipe defines step_<name> functions for some of the steps
#   extract configure build install check
# (or lists its own order in ETABLI_STEPS). The driver runs them in order, each in a subshell with
# set -e -o pipefail -x, starting in $BUILD.
#
# Variables: SRC BUILD PREFIX TARBALL NTHREAD, ETABLI_NAME ETABLI_VERSION ETABLI_COMPILER_NAME ...,
# ETABLI_<KEY> for the other keys of the catalogue entry. The compiler module and the modules of the
# required libraries are loaded.

# Default extraction: the tarball into $SRC, without its top directory
# (whatever it is called; some tarballs have paths like ./hdf5-1.14.6/...)
step_extract ()
{
  rm -rf "$SRC" "$BUILD/unpack"
  mkdir -p "$BUILD/unpack"
  tar -xf "$TARBALL" -C "$BUILD/unpack"
  local top=("$BUILD"/unpack/*)
  if [ ${#top[@]} -eq 1 ] && [ -d "${top[0]}" ]
  then
    mv "${top[0]}" "$SRC"
    rmdir "$BUILD/unpack"
  else
    mv "$BUILD/unpack" "$SRC"
  fi
}

etabli_steps ()
{
  local s
  for s in ${ETABLI_STEPS:-extract configure build install check}
  do
    declare -F "step_$s" > /dev/null && echo $s
  done
}

etabli_run_step ()
{
  (
    set -e -o pipefail
    set -x
    cd "$BUILD"
    "step_$1"
  )
}

for etabli_s in extract configure build install check
do
  eval "etabli_$etabli_s () { etabli_run_step $etabli_s; }"
done
unset etabli_s

# A small C and Fortran program, compiled (and run when possible) by the check steps
etabli_hello ()
{
  mkdir -p "$BUILD/check"
  cd "$BUILD/check"
  cat > hello.c << 'EOC'
#include <stdio.h>
int main (void) { printf ("hello from C\n"); return 0; }
EOC
  cat > hello.f90 << 'EOF90'
program hello
  print *, 'hello from Fortran'
end program
EOF90
}

# On a native label: pin the clang-based drivers (icx, amdclang) to the host's gcc, the one UCX and the core libraries
# are built with. By themselves they take the newest /usr/lib/gcc/<triple>/<N>, which may have no C++ headers (e.g. a
# gcc 14 runtime next to a full gcc 13). Arguments: the drivers' configuration files.
etabli_pin_gcc ()
{
  [ -n "$ETABLI_GCC_INSTALL_DIR" ] || return 0
  local f
  for f in "$@"
  do
    chmod u+w "$f" 2> /dev/null || true
    printf '\n--gcc-install-dir=%s\n' "$ETABLI_GCC_INSTALL_DIR" >> "$f"
  done
}

# Intel's runtime libraries (libimf, libsvml, libifcoremt...) are not found at run time without an rpath
etabli_compiler_ldflags ()
{
  if [ "$ETABLI_COMPILER_NAME" = intel ] && [ -n "$CMPLR_ROOT" ]
  then
    echo "-Wl,-rpath,$CMPLR_ROOT/lib"
  fi
}
