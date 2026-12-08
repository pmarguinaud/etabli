# UCX, built with the image's gcc; used by OpenMPI (ROCm, Intel). NVHPC brings its own, in HPC-X.

step_configure ()
{
  cd "$SRC"
  # --enable-mt is mandatory: MASTERODB requests MPI_THREAD_MULTIPLE, and the UCX pml declines to be
  # selected when the UCP worker does not support it.
  #
  # CFLAGS/CXXFLAGS and --disable-openmp are needed to build UCX 1.17.0 with gcc >= 14:
  #   * UCX hardcodes -Werror in its BASE_CFLAGS
  #   * async.c uses pre-C23 function pointer idioms, rejected by default in C23
  #   * the perftest includes <omp.h> inside an extern "C" block, and the gcc 15 header has templates
  ./configure --prefix="$PREFIX" \
    --enable-mt --enable-optimizations \
    --with-verbs --with-mlx5-dv --with-rc --with-dc --with-ud --enable-cma \
    --without-cuda --without-rocm --without-knem --without-xpmem \
    --without-java --without-go --disable-openmp \
    --disable-logging --disable-debug --disable-assertions \
    CFLAGS="-Wno-error -std=gnu17" CXXFLAGS="-Wno-error"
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
  "$PREFIX/bin/ucx_info" -v
  # the InfiniBand transports must be there, even where there is no InfiniBand card (e.g. a build machine)
  ls "$PREFIX"/lib/ucx/libuct_ib.so
}
