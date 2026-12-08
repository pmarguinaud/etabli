#!/bin/bash
# %post of revision r1: runs inside the image being built, as (fake) root.
# Parameters come from /etabli/build/params.sh, written by `etabli image build`.

set -eux

source /etabli/build/params.sh

export DEBIAN_FRONTEND=noninteractive
export TZ=$TIMEZONE

ln -fs /usr/share/zoneinfo/$TIMEZONE /etc/localtime
echo "$TIMEZONE" > /etc/timezone

# Use the snapshot only: never touch the live archive, otherwise newer packages
# (e.g. libssl3t64) get installed and conflict with the snapshot

rm -rf /etc/apt/sources.list /etc/apt/sources.list.d/* /var/lib/apt/lists/*

cat > /etc/apt/sources.list << DEB
deb https://snapshot.ubuntu.com/ubuntu/$SNAPSHOT/ $CODENAME main restricted universe multiverse
deb https://snapshot.ubuntu.com/ubuntu/$SNAPSHOT/ $CODENAME-updates main restricted universe multiverse
deb https://snapshot.ubuntu.com/ubuntu/$SNAPSHOT/ $CODENAME-security main restricted universe multiverse
DEB

echo 'Acquire::Retries "5";' > /etc/apt/apt.conf.d/80retries

# snapshot.ubuntu.com redirects http to https, and the base image has no CA certificates;
# bootstrap ca-certificates without TLS verification (packages are still checked
# against the GPG-signed Release files), then add the site certificates copied by %files

apt-get -o Acquire::https::Verify-Peer=false update
apt-get -o Acquire::https::Verify-Peer=false install -y ca-certificates
update-ca-certificates

# From now on, TLS is verified

apt-get update
apt-get full-upgrade -y
apt-get install -y unminimize
yes | unminimize

grep -v '^ *#' /etabli/build/packages.list | xargs apt-get install -y

if [ -n "$LOCALE" ]
then
  sed -i "s/^# *$LOCALE /$LOCALE /" /etc/locale.gen
  locale-gen
fi

mandb -q

# apt-file reads /var/lib/apt/lists at runtime, so the lists are kept
apt-file update

echo 'source /usr/share/modules/init/bash' >> /etc/bash.bashrc

rm -rf /home/ubuntu

apt-get clean

source /etabli/build/finish.sh
