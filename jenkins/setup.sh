#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
mkdir -p .secrets
for name in admin-password webhook-secret; do
  if [ ! -s ".secrets/$name" ]; then
    openssl rand -hex 32 > ".secrets/$name"
  fi
done
mkdir -p .secrets/deploy
docker build -t shuttlescope-ci:local -f ci/Dockerfile .
docker compose -p shuttlescope-ci -f jenkins/compose.yml up -d --build
echo 'Jenkins: http://localhost:8080/job/jenkinsJob/'
echo 'Username: admin; password is in .secrets/admin-password'
