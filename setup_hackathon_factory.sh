#!/usr/bin/env bash
# =============================================================================
# Autonomous Hackathon Factory — RunPod Production Bootstrap
# Target: 1x RTX 4090 (24GB) or A100 (80GB) | Ollama + Dify + SearXNG
# =============================================================================
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive
export OLLAMA_HOST="0.0.0.0:11434"
export OLLAMA_NUM_PARALLEL=1
export OLLAMA_MAX_LOADED_MODELS=1
export OLLAMA_KEEP_ALIVE="5m"
export OLLAMA_FLASH_ATTENTION=1

FACTORY_ROOT="${FACTORY_ROOT:-/opt/hackathon-factory}"
LOG_DIR="${FACTORY_ROOT}/logs"
DATA_DIR="${FACTORY_ROOT}/data"
MODELS_DIR="${FACTORY_ROOT}/models"
GPU_VRAM_GB="${GPU_VRAM_GB:-24}"

log() { echo "[$(date -Iseconds)] $*" | tee -a "${LOG_DIR}/bootstrap.log"; }
die() { log "FATAL: $*"; exit 1; }

require_root() {
  [[ "${EUID}" -eq 0 ]] || die "Run as root: sudo bash setup_hackathon_factory.sh"
}

detect_gpu() {
  if command -v nvidia-smi &>/dev/null; then
    GPU_NAME=$(nvidia-smi --query-gpu=name --format=csv,noheader | head -1)
    GPU_VRAM_MB=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -1)
    GPU_VRAM_GB=$((GPU_VRAM_MB / 1024))
    log "Detected GPU: ${GPU_NAME} (${GPU_VRAM_GB}GB VRAM)"
  else
    log "WARN: nvidia-smi not found; assuming ${GPU_VRAM_GB}GB VRAM"
  fi
}

install_base_packages() {
  log "Updating system packages..."
  apt-get update -y
  apt-get upgrade -y
  apt-get install -y \
    git curl wget ca-certificates gnupg lsb-release \
    jq unzip htop tmux python3 python3-pip python3-venv \
    build-essential libssl-dev zlib1g-dev libbz2-dev \
    libreadline-dev libsqlite3-dev libncursesw5-dev xz-utils \
    tk-dev libxml2-dev libxmlsec1-dev libffi-dev liblzma-dev \
    poppler-utils libreoffice-impress ffmpeg
}

install_docker() {
  if command -v docker &>/dev/null; then
    log "Docker already installed: $(docker --version)"
    return
  fi
  log "Installing Docker Engine + Compose V2..."
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg | gpg --dearmor -o /etc/apt/keyrings/docker.gpg
  chmod a+r /etc/apt/keyrings/docker.gpg
  echo \
    "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
    https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "${VERSION_CODENAME}") stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -y
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  systemctl enable docker
  systemctl start docker
}

install_nvidia_container_toolkit() {
  if dpkg -l | grep -q nvidia-container-toolkit; then
    log "NVIDIA Container Toolkit already installed"
    return
  fi
  log "Installing NVIDIA Container Toolkit..."
  curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey \
    | gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
  curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
    | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
    > /etc/apt/sources.list.d/nvidia-container-toolkit.list
  apt-get update -y
  apt-get install -y nvidia-container-toolkit
  nvidia-ctk runtime configure --runtime=docker
  systemctl restart docker
}

install_ollama() {
  if command -v ollama &>/dev/null; then
    log "Ollama already installed: $(ollama --version 2>/dev/null || echo 'unknown')"
  else
    log "Installing Ollama..."
    curl -fsSL https://ollama.com/install.sh | sh
  fi

  mkdir -p /etc/systemd/system/ollama.service.d
  cat > /etc/systemd/system/ollama.service.d/override.conf <<'EOF'
[Service]
Environment="OLLAMA_HOST=0.0.0.0:11434"
Environment="OLLAMA_NUM_PARALLEL=1"
Environment="OLLAMA_MAX_LOADED_MODELS=1"
Environment="OLLAMA_KEEP_ALIVE=5m"
Environment="OLLAMA_FLASH_ATTENTION=1"
Environment="OLLAMA_MAX_QUEUE=512"
LimitNOFILE=1048576
EOF

  systemctl daemon-reload
  systemctl enable ollama
  systemctl restart ollama

  for i in $(seq 1 60); do
    if curl -sf http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
      log "Ollama API ready"
      return
    fi
    sleep 2
  done
  die "Ollama failed to start within 120s"
}

pull_model_stack() {
  log "Pulling specialized model stack (this may take 30-90 minutes)..."

  # Core reasoning + jury (fits 24GB at Q4)
  ollama pull deepseek-r1:14b

  # Code generation (32B Q4 ~18GB — exclusive load)
  ollama pull qwen2.5-coder:32b

  # Vision auditor (~7-8GB)
  ollama pull llama3.2-vision:latest

  if [[ "${GPU_VRAM_GB}" -ge 48 ]]; then
    log "High-VRAM mode: pulling llama3.3:70b for copywriting + personas"
    ollama pull llama3.3:70b
  else
    log "24GB mode: pulling gemma2:27b for copywriting + personas (70B would OOM)"
    ollama pull gemma2:27b
  fi

  log "Model stack pull complete:"
  ollama list
}

create_factory_layout() {
  log "Creating factory directory layout at ${FACTORY_ROOT}..."
  mkdir -p \
    "${FACTORY_ROOT}"/{config/{ollama,searxng,dify,sandbox},orchestrator,agents,prompts,scripts,workflows} \
    "${DATA_DIR}"/{uploads,knowledge,vector,outputs/{slides,reports,png,python},search_cache} \
    "${MODELS_DIR}" \
    "${LOG_DIR}"

  if [[ -d "$(dirname "$0")" ]]; then
    SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
    rsync -a --exclude='data/' --exclude='logs/' "${SRC_DIR}/" "${FACTORY_ROOT}/" 2>/dev/null || \
      cp -r "${SRC_DIR}/config" "${SRC_DIR}/orchestrator" "${SRC_DIR}/agents" \
            "${SRC_DIR}/prompts" "${SRC_DIR}/scripts" "${SRC_DIR}/workflows" \
            "${SRC_DIR}/docker-compose.yml" "${SRC_DIR}/.env.example" "${FACTORY_ROOT}/" 2>/dev/null || true
  fi
}

configure_docker_network_routing() {
  log "Configuring Docker host-gateway routing for Ollama + search APIs..."

  # Ensure host.docker.internal resolves on Linux Docker
  if ! grep -q "host.docker.internal" /etc/hosts 2>/dev/null; then
    echo "127.0.0.1 host.docker.internal" >> /etc/hosts
  fi

  cat > /etc/docker/daemon.json <<'EOF'
{
  "default-address-pools": [{"base": "172.17.0.0/16", "size": 24}],
  "live-restore": true,
  "log-driver": "json-file",
  "log-opts": {"max-size": "50m", "max-file": "5"},
  "features": {"buildkit": true}
}
EOF
  systemctl restart docker

  # UFW: allow Docker bridge to reach host Ollama
  if command -v ufw &>/dev/null && ufw status | grep -q "Status: active"; then
    ufw allow from 172.16.0.0/12 to any port 11434 proto tcp comment 'Ollama for Dify'
    ufw allow 8080/tcp comment 'SearXNG'
    ufw allow 80/tcp comment 'Dify Web'
    ufw allow 443/tcp comment 'Dify HTTPS'
  fi
}

generate_nginx_certs() {
  local cert_dir="${FACTORY_ROOT}/config/nginx/certs"
  mkdir -p "${cert_dir}"
  if [[ ! -f "${cert_dir}/selfsigned.crt" ]]; then
    log "Generating self-signed TLS certs for nginx..."
    openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
      -keyout "${cert_dir}/selfsigned.key" \
      -out "${cert_dir}/selfsigned.crt" \
      -subj "/CN=hackathon-factory"
  fi
}

deploy_dify_stack() {
  log "Deploying Dify + SearXNG Docker stack..."
  cd "${FACTORY_ROOT}"
  generate_nginx_certs

  if [[ ! -f .env ]]; then
    cp .env.example .env
    SECRET=$(openssl rand -hex 32)
    sed -i "s/^SECRET_KEY=.*/SECRET_KEY=${SECRET}/" .env
    sed -i "s|^FACTORY_ROOT=.*|FACTORY_ROOT=${FACTORY_ROOT}|" .env
    sed -i "s/^GPU_VRAM_GB=.*/GPU_VRAM_GB=${GPU_VRAM_GB}/" .env
  fi

  docker compose pull
  docker compose up -d

  log "Waiting for Dify API health..."
  for i in $(seq 1 90); do
    if curl -sf http://127.0.0.1:5001/health >/dev/null 2>&1; then
      log "Dify API healthy"
      break
    fi
    sleep 3
  done
}

install_orchestrator_venv() {
  log "Installing Python orchestrator dependencies..."
  python3 -m venv "${FACTORY_ROOT}/orchestrator/.venv"
  "${FACTORY_ROOT}/orchestrator/.venv/bin/pip" install --upgrade pip
  "${FACTORY_ROOT}/orchestrator/.venv/bin/pip" install \
    httpx pydantic python-dotenv aiofiles tenacity jinja2 pyyaml
}

create_systemd_services() {
  log "Creating systemd services..."

  cat > /etc/systemd/system/hackathon-orchestrator.service <<EOF
[Unit]
Description=Hackathon Factory Pipeline Orchestrator
After=ollama.service docker.service
Requires=ollama.service

[Service]
Type=simple
User=root
WorkingDirectory=${FACTORY_ROOT}/orchestrator
Environment=FACTORY_ROOT=${FACTORY_ROOT}
Environment=OLLAMA_BASE_URL=http://127.0.0.1:11434
Environment=DIFY_API_URL=http://127.0.0.1:5001
Environment=GPU_VRAM_GB=${GPU_VRAM_GB}
ExecStart=${FACTORY_ROOT}/orchestrator/.venv/bin/python ${FACTORY_ROOT}/orchestrator/pipeline_runner.py
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF

  systemctl daemon-reload
  systemctl enable hackathon-orchestrator.service
}

print_summary() {
  cat <<EOF

================================================================================
  AUTONOMOUS HACKATHON FACTORY — DEPLOYMENT COMPLETE
================================================================================
  Factory Root : ${FACTORY_ROOT}
  Ollama API   : http://127.0.0.1:11434  (Docker: http://host.docker.internal:11434)
  Dify Web     : http://$(hostname -I | awk '{print $1}'):80
  Dify API     : http://127.0.0.1:5001
  SearXNG      : http://127.0.0.1:8080  (Docker: http://searxng:8080)
  Sandbox      : http://127.0.0.1:8194

  VRAM Policy  : OLLAMA_NUM_PARALLEL=1, OLLAMA_MAX_LOADED_MODELS=1
  Models       : deepseek-r1:14b | qwen2.5-coder:32b | llama3.2-vision | $(
    [[ "${GPU_VRAM_GB}" -ge 48 ]] && echo "llama3.3:70b" || echo "gemma2:27b"
  )

  Next Steps:
    1. Open Dify Web UI and import workflows/hackathon_factory_pipeline.yml
    2. Configure Ollama provider: Base URL = http://host.docker.internal:11434
    3. Upload competition materials to ${DATA_DIR}/uploads/
    4. Run: systemctl start hackathon-orchestrator
    5. Follow ${FACTORY_ROOT}/DEPLOYMENT_CHECKLIST.md

================================================================================
EOF
}

main() {
  require_root
  mkdir -p "${LOG_DIR}"
  log "=== Hackathon Factory Bootstrap START ==="
  detect_gpu
  install_base_packages
  install_docker
  install_nvidia_container_toolkit
  create_factory_layout
  install_ollama
  pull_model_stack
  configure_docker_network_routing
  install_orchestrator_venv
  deploy_dify_stack
  create_systemd_services
  print_summary
  log "=== Hackathon Factory Bootstrap COMPLETE ==="
}

main "$@"
