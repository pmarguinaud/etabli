# netCDF-Fortran on netCDF-C

step_configure ()
{
  cd "$SRC"
  CPPFLAGS="-I$NETCDF_C_ROOT/include" \
  FCFLAGS="-fPIC" \
  LDFLAGS="-L$NETCDF_C_ROOT/lib -Wl,-rpath,$NETCDF_C_ROOT/lib -L$HDF5_ROOT/lib -Wl,-rpath,$HDF5_ROOT/lib $(etabli_compiler_ldflags)" \
  ./configure --prefix="$PREFIX"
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
  nf-config --all
  ls "$PREFIX"/include/netcdf.mod
}
