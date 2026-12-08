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
