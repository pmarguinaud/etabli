#!/bin/bash
# %post of revision rN+1: adds packages to rN, from the same apt snapshot.
# Parameters come from /etabli/build/params.sh, written by `etabli image build`.

set -eux

source /etabli/build/params.sh

export DEBIAN_FRONTEND=noninteractive

apt-get update
apt-get install -y --no-upgrade $ADD_PACKAGES

mandb -q
apt-file update
apt-get clean

source /etabli/build/finish.sh
