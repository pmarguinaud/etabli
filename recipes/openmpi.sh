# OpenMPI on the core UCX, for the compilers that do not bring their own MPI (ROCm, Intel)

step_configure ()
{
  cd "$SRC"
  # --with-ucx       : without UCX, OpenMPI 5 has no native InfiniBand transport (the openib BTL was
  #                    removed in 5.x) and falls back to TCP over IPoIB
  # --disable-oshmem : OSHMEM is built as soon as UCX is found, and does not compile with amdclang
  #                    (integer to pointer conversion, an error in C23)
  # --with-pmix      : srun --mpi=pmix starts the ranks (Slurm with PMIx v3 on Belenos/Taranis); the system's
  #                    PMIx (the image has it), else, on a host without it (native label), OpenMPI's own
  local pmix=--with-pmix
  if ! pkg-config --exists pmix 2> /dev/null && [ ! -f /usr/include/pmix.h ]
  then
    pmix=--with-pmix=internal
  fi
  CFLAGS="-Wno-error=int-conversion" \
  LDFLAGS="$(etabli_compiler_ldflags)" \
  ./configure --prefix="$PREFIX" "$pmix" --with-ucx="$UCX_ROOT" --disable-oshmem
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
  etabli_hello
  local info
  info=$(ompi_info)
  grep -E "Open MPI:|MCA pml: ucx|MCA (pmix|ess)" <<< "$info"
  grep -q "MCA pml: ucx" <<< "$info"
  mpicc -o hello-c hello.c && ./hello-c
  mpifort -o hello-f hello.f90 && ./hello-f
}
