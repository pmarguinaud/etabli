# netCDF-C on HDF5

step_configure ()
{
  cd "$SRC"
  CFLAGS="-I$HDF5_ROOT/include -fPIC" \
  LDFLAGS="-L$HDF5_ROOT/lib -Wl,-rpath,$HDF5_ROOT/lib $(etabli_compiler_ldflags)" \
  ./configure --prefix="$PREFIX" --disable-dap
}

step_build ()
{
  cd "$SRC"
  make -j"$NTHREAD"
}

step_install ()
{
  cd "$SRC"
  make install
}

step_check ()
{
  module load "$ETABLI_NAME/$ETABLI_VERSION"
  nc-config --all
  test "$(nc-config --has-nc4)" = yes
}
