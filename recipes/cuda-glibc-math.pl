#!/usr/bin/env perl

# Make the math headers of CUDA 12 (crt/math_functions.h and .hpp) usable
# with glibc >= 2.41.
#
# glibc 2.41 declares sinpi, sinpif, cospi and cospif, and glibc 2.42 rsqrt
# and rsqrtf (C23 functions), with __THROW (noexcept in C++); CUDA 12
# declares the same functions without exception specification, and nvcc
# stops on "exception specification is incompatible with that of previous
# function". NVIDIA fixed this in CUDA 13.0 (sinpi, cospi) and 13.2.1
# (rsqrt); this script makes the same change in the headers of an older
# CUDA: the declarations get glibc's specifier when (and only when) glibc
# declares the functions, and the host fallbacks of sinpi and cospi are
# left out when glibc provides them. With an older glibc, the patched
# headers are equivalent to the original ones.
#
# Usage: cuda-glibc-math.pl INCLUDE_DIR...
#
# INCLUDE_DIR is a CUDA include directory (.../targets/x86_64-linux/include).
# The original files are kept as FILE.etabli-orig. A directory that was
# already patched, or whose headers already have NVIDIA's fix, is left alone;
# headers that look like neither are refused (exit status 1).

use strict;
use warnings;

my $GUARD = << 'EOC';

/* Added by etabli (cuda-glibc-math.pl): glibc >= 2.41 declares sinpi, sinpif,
   cospi and cospif, and glibc >= 2.42 rsqrt and rsqrtf (C23), with __THROW
   (noexcept in C++); our declarations must have the same specifier. */
#if defined(__linux__) && !defined(__ANDROID__) && !defined(__QNX__)
#include <features.h>
#endif
#define __NV_GLIBC_PI_FUNCS 0
#define __NV_GLIBC_RSQRT_FUNCS 0
#if defined(__GLIBC__) && defined(__GLIBC_PREREQ) && defined(__GLIBC_USE)
#if __GLIBC_USE (IEC_60559_FUNCS_EXT_C23)
#if __GLIBC_PREREQ(2,41)
#undef __NV_GLIBC_PI_FUNCS
#define __NV_GLIBC_PI_FUNCS 1
#endif
#if __GLIBC_PREREQ(2,42)
#undef __NV_GLIBC_RSQRT_FUNCS
#define __NV_GLIBC_RSQRT_FUNCS 1
#endif
#endif
#endif
#if __NV_GLIBC_PI_FUNCS
#define __NV_GLIBC_PI_SPECIFIER __THROW
#else
#define __NV_GLIBC_PI_SPECIFIER
#endif
#if __NV_GLIBC_RSQRT_FUNCS
#define __NV_GLIBC_RSQRT_SPECIFIER __THROW
#else
#define __NV_GLIBC_RSQRT_SPECIFIER
#endif
EOC

my @PI = qw (sinpi sinpif cospi cospif);
my @RSQRT = qw (rsqrt rsqrtf);

sub slurp
{
  my $file = shift;
  open (my $fh, '<', $file) or die ("Cannot open $file: $!");
  local $/;
  my $text = <$fh>;
  close ($fh);
  return $text;
}

sub spit
{
  my ($file, $text) = @_;
  my $mode = (stat ($file))[2] & 07777;
  chmod (($mode | 0200), $file) or die ("Cannot chmod $file: $!");
  open (my $fh, '>', $file) or die ("Cannot write $file: $!");
  print $fh $text;
  close ($fh) or die ("Cannot write $file: $!");
  chmod ($mode, $file) or die ("Cannot chmod $file: $!");
}

# Replace each match of $re by what $by returns (the captures are set when it
# runs); die unless there are exactly $count matches
sub subst
{
  my ($text, $re, $by, $count, $what) = @_;
  my $n = ($$text =~ s/$re/$by->()/ge) || 0;
  die ("$what: $n match(es), $count expected\n") unless ($n == $count);
}

# The device declarations of CUDA 12, without exception specification
sub oldDeclarations
{
  my $text = shift;
  return grep { $text =~ m/__device_builtin__ \w+ +$_\(\w+ x\);/ } (@PI, @RSQRT);
}

sub patchHeader
{
  my $text = shift;

  &subst ($text, qr/(#define __MATH_FUNCTIONS_H__\n)/, sub { "$1$GUARD" }, 1, 'include guard');

  # device (and host) declarations
  for my $f (@RSQRT)
    {
      &subst ($text, qr/(__device_builtin__ \w+ +$f\(\w+ x\));/, sub { "$1 __NV_GLIBC_RSQRT_SPECIFIER;" }, 1, $f);
    }
  for my $f (@PI)
    {
      &subst ($text, qr/(__device_builtin__ \w+ +$f\(\w+ x\));/, sub { "$1 __NV_GLIBC_PI_SPECIFIER;" }, 1, $f);
    }

  # host fallbacks, for compilers other than nvcc (!__CUDACC__)
  &subst ($text, qr/^__func__\((\w+ rsqrtf?\(\w+ a\))\);/m, sub { "__func__($1 __NV_GLIBC_RSQRT_SPECIFIER);" }, 2, 'rsqrt host declarations');
  for my $f (@PI)
    {
      &subst ($text, qr/^(__func__\(\w+ $f\(\w+ a\)\);)$/m, sub { "#if ! __NV_GLIBC_PI_FUNCS\n$1\n#endif" }, 1, "$f host declaration");
    }
}

sub patchSource
{
  my $text = shift;

  &subst ($text, qr/^__func__\((\w+ rsqrtf?\(const \w+ a\))\)$/m, sub { "__func__($1 __NV_GLIBC_RSQRT_SPECIFIER)" }, 2, 'rsqrt host definitions');
  for my $f (@PI)
    {
      &subst ($text, qr/^(__func__\((?:const )?\w+ $f\((?:const )?\w+ a\)\)\n\{\n.*?\n\}\n)/ms,
              sub { "#if ! __NV_GLIBC_PI_FUNCS\n$1#endif\n" }, 1, "$f host definition");
    }
}

sub patchDirectory
{
  my $dir = shift;

  my $h = "$dir/crt/math_functions.h";
  my $hpp = "$dir/crt/math_functions.hpp";

  for my $file ($h, $hpp)
    {
      die ("$file: not found\n") unless (-f $file);
    }

  my $text_h = &slurp ($h);
  my $text_hpp = &slurp ($hpp);

  if (index ($text_h, 'cuda-glibc-math.pl') >= 0)
    {
      print "$dir: already patched\n";
      return;
    }

  my @old = &oldDeclarations ($text_h);

  if (! @old)
    {
      print "$dir: nothing to do (no declaration without exception specification)\n";
      return;
    }

  die ("$dir: unexpected headers: only @old declared without exception specification\n")
    unless (scalar (@old) == scalar (@PI) + scalar (@RSQRT));

  # all substitutions are checked before anything is written
  eval
    {
      &patchHeader (\$text_h);
      &patchSource (\$text_hpp);
    };
  die ("$dir: unexpected headers: $@") if ($@);

  # installed trees are read-only: the directory is made writable for the copies
  my $crt = "$dir/crt";
  my $mode = (stat ($crt))[2] & 07777;
  chmod (($mode | 0200), $crt) or die ("Cannot chmod $crt: $!");

  for my $file ($h, $hpp)
    {
      next if (-f "$file.etabli-orig");
      # (perl-base only: no File::Copy)
      open (my $fh, '>', "$file.etabli-orig") or die ("Cannot write $file.etabli-orig: $!");
      print $fh &slurp ($file);
      close ($fh) or die ("Cannot write $file.etabli-orig: $!");
      chmod (((stat ($file))[2] & 07777), "$file.etabli-orig") or die ("Cannot chmod $file.etabli-orig: $!");
    }

  &spit ($h, $text_h);
  &spit ($hpp, $text_hpp);

  chmod ($mode, $crt) or die ("Cannot chmod $crt: $!");

  print "$dir: patched\n";
}

die ("Usage: $0 INCLUDE_DIR...\n") unless (@ARGV);

for my $dir (@ARGV)
  {
    eval
      {
        &patchDirectory ($dir);
      };
    if ($@)
      {
        print STDERR $@;
        exit (1);
      }
  }
