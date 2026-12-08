set prefix @PREFIX@

setenv ROCM_PATH $prefix
setenv CC  amdclang
setenv CXX amdclang++
setenv FC  amdflang
setenv F90 amdflang
setenv F77 amdflang
setenv CPP cpp

prepend-path PATH            $prefix/lib/llvm/bin
prepend-path PATH            $prefix/bin
prepend-path LD_LIBRARY_PATH $prefix/lib/llvm/lib
prepend-path LD_LIBRARY_PATH $prefix/lib
prepend-path CMAKE_PREFIX_PATH $prefix

# rpaths for programs that must run without the module: see USER.md
append-path --delim " " ETABLI_LDFLAGS -Wl,-rpath,$prefix/lib/llvm/lib
append-path --delim " " ETABLI_LDFLAGS -Wl,-rpath,$prefix/lib
