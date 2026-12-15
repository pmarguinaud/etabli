#!/bin/bash
# %post of revision rN+1: adds packages to rN, from the same apt snapshot.
# Parameters come from /etabli/build/params.sh, written by `etabli image build`.

set -eux

source /etabli/build/params.sh

export DEBIAN_FRONTEND=noninteractive

# a revision may only change the environment (%environment): no package, nothing to fetch
if [ -n "$ADD_PACKAGES" ]
then
  apt-get update
  apt-get install -y --no-upgrade $ADD_PACKAGES

  mandb -q
  apt-file update
  apt-get clean
fi

source /etabli/build/finish.sh
