#!/usr/bin/env bash
# Checks this machine against the platform's hardware targets and prints a
# PASS / WARN / FAIL line for each. Run on the processing workstation:
#   bash scripts/check_workstation.sh [/path/to/archive]
set -uo pipefail
ARCHIVE="${1:-./data}"
mkdir -p "$ARCHIVE"
pass(){ printf "  PASS  %s\n" "$*"; }
warn(){ printf "  WARN  %s\n" "$*"; }
fail(){ printf "  FAIL  %s\n" "$*"; }

echo "Workstation check ($(hostname), $(date -Iseconds))"

cores=$(nproc)
if   (( cores >= 16 )); then pass "CPU: $cores threads (recommended 16+)"
elif (( cores >= 8 ));  then warn "CPU: $cores threads (minimum 8, recommended 16+)"
else fail "CPU: $cores threads (minimum 8)"; fi

ram=$(awk '/MemTotal/ {printf "%d", $2/1024/1024}' /proc/meminfo)
if   (( ram >= 64 )); then pass "RAM: ${ram} GB (recommended 64-128)"
elif (( ram >= 31 )); then warn "RAM: ${ram} GB (minimum 32, recommended 64+ for large photo sets)"
else fail "RAM: ${ram} GB (minimum 32)"; fi

if command -v nvidia-smi >/dev/null 2>&1; then
  vram=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -1)
  name=$(nvidia-smi --query-gpu=name --format=csv,noheader | head -1)
  vram_gb=$(( (vram + 512) / 1024 ))  # 8151 MiB is an 8 GB card
  if   (( vram_gb >= 12 )); then pass "GPU: $name, ${vram_gb} GB"
  elif (( vram_gb >= 8 ));  then warn "GPU: $name, ${vram_gb} GB (recommended 12+)"
  else fail "GPU: $name, ${vram_gb} GB (minimum 8)"; fi
  if docker info 2>/dev/null | grep -qi nvidia; then pass "Docker NVIDIA runtime present (use docker-compose.gpu.yml)"
  else warn "NVIDIA Container Toolkit not detected: GPU won't be used by NodeODM"; fi
else
  warn "No NVIDIA GPU detected: processing will be CPU-only (slower feature matching)"
fi

free_gb=$(df -BG --output=avail "$ARCHIVE" | tail -1 | tr -dc 0-9)
# Under WSL the Linux disk is a virtual disk that reports ~1 TB free no matter
# how full the Windows drive behind it is. Use the Windows drive's real free space.
if grep -qi microsoft /proc/version 2>/dev/null && [ -d /mnt/c ]; then
  host_free=$(df -BG --output=avail /mnt/c | tail -1 | tr -dc 0-9)
  echo "  INFO  WSL detected: archive lives on the Windows C: drive (${host_free} GB really free)"
  if (( host_free < free_gb )); then free_gb=$host_free; fi
fi
if   (( free_gb >= 2000 )); then pass "Free disk at $ARCHIVE: ${free_gb} GB"
elif (( free_gb >= 500 ));  then warn "Free disk at $ARCHIVE: ${free_gb} GB (plan 2 TB NVMe + 8 TB archive)"
else fail "Free disk at $ARCHIVE: ${free_gb} GB"; fi

# Sequential write speed (2 GB, bypassing cache). NVMe should be well over 1000 MB/s.
tmpf="$ARCHIVE/.speedtest.$$"
speed=$(dd if=/dev/zero of="$tmpf" bs=1M count=2048 oflag=direct 2>&1 | awk '/copied/ {print $(NF-1), $NF}')
# Some filesystems (e.g. WSL) refuse O_DIRECT; fall back to a flushed write.
[ -z "$speed" ] && speed=$(dd if=/dev/zero of="$tmpf" bs=1M count=2048 conv=fdatasync 2>&1 | awk '/copied/ {print $(NF-1), $NF}')
rm -f "$tmpf"
echo "  INFO  Disk write speed: ${speed:-unknown}"

if command -v docker >/dev/null 2>&1; then
  pass "Docker $(docker version --format '{{.Server.Version}}' 2>/dev/null || echo '(daemon not running)')"
  docker compose version >/dev/null 2>&1 && pass "Docker Compose plugin present" || fail "Docker Compose plugin missing"
else
  fail "Docker not installed"
fi
