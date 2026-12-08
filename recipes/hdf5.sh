# HDF5 with Fortran

step_configure ()
{
  if [ "$ETABLI_COMPILER_NAME" = rocm ]
  then
    # amdflang: configure fails; CMake works
    FFLAGS="-Wl,--allow-shlib-undefined" \
    cmake -S "$SRC" -B "$BUILD/cmake" -DCMAKE_INSTALL_PREFIX="$PREFIX" \
          -DHDF5_ENABLE_Z_LIB_SUPPORT=ON -DHDF5_BUILD_FORTRAN=ON
  else
    cd "$SRC"
    LDFLAGS="$(etabli_compiler_ldflags)" \
    ./configure --prefix="$PREFIX" --enable-fortran
  fi
}

step_build ()
{
  if [ "$ETABLI_COMPILER_NAME" = rocm ]
  then
    cmake --build "$BUILD/cmake" -j"$NTHREAD"
  else
    cd "$SRC"
    make -j"$NTHREAD"
  fi
}

step_install ()
{
  if [ "$ETABLI_COMPILER_NAME" = rocm ]
  then
    cmake --install "$BUILD/cmake"
  else
    cd "$SRC"
    make install
  fi
}

step_check ()
{
  module load "$ETABLI_NAME/$ETABLI_VERSION"
  ls "$PREFIX"/include/hdf5.mod
  ls "$PREFIX"/lib/libhdf5_fortran.so
}
