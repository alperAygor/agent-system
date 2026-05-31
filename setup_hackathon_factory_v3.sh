#!/usr/bin/env bash
# =============================================================================
# Autonomous Hackathon Factory v3 — RunPod Production Bootstrap
# Ollama + Dify + MCP Gateway + Langfuse + SearXNG + Qdrant RAG
# Target: RTX 4090 24GB | A100 80GB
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
GPU_VRAM_GB="${GPU_VRAM_GB:-24}"

log() { echo "[$(date -Iseconds)] $*" | tee -a "${LOG_DIR}/bootstrap.log"; }
die() { log "FATAL: $*"; exit 1; }

require_root() {
  [[ "${EUID}" -eq 0 ]] || die "Run as root: sudo bash setup_hackathon_factory_v3.sh"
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
    poppler-utils libreoffice-impress ffmpeg openssl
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
    log "Ollama already installed"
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
    curl -sf http://127.0.0.1:11434/api/tags >/dev/null 2>&1 && { log "Ollama API ready"; return; }
    sleep 2
  done
  die "Ollama failed to start within 120s"
}

pull_model_stack() {
  log "Pulling specialized model stack..."
  ollama pull deepseek-r1:14b
  ollama pull qwen2.5-coder:32b
  ollama pull llama3.2-vision:latest
  ollama pull nomic-embed-text

  if [[ "${GPU_VRAM_GB}" -ge 48 ]]; then
    log "High-VRAM: pulling llama3.3:70b"
    ollama pull llama3.3:70b
  else
    log "24GB mode: pulling gemma2:27b"
    ollama pull gemma2:27b
  fi
  ollama list
}

create_factory_layout() {
  log "Creating factory directory layout..."
  mkdir -p \
    "${FACTORY_ROOT}"/{config/{ollama,searxng,dify,sandbox,mcp-gateway,langfuse},orchestrator,agents,prompts,scripts,workflows,docs} \
    "${DATA_DIR}"/{uploads,knowledge,vector,outputs/{slides,reports,png,python,mcp_workspace},search_cache,rag_index} \
    "${LOG_DIR}"

  SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
  if [[ "${SRC_DIR}" != "${FACTORY_ROOT}" ]]; then
    rsync -a --exclude='data/' --exclude='logs/' "${SRC_DIR}/" "${FACTORY_ROOT}/" 2>/dev/null || true
  fi
}

configure_network_routing() {
  log "Configuring Docker host-gateway for Ollama, MCP, Langfuse..."
  grep -q "host.docker.internal" /etc/hosts 2>/dev/null || \
    echo "127.0.0.1 host.docker.internal" >> /etc/hosts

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

  if command -v ufw &>/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then
    ufw allow from 172.16.0.0/12 to any port 11434 proto tcp comment 'Ollama'
    ufw allow 3000/tcp comment 'Langfuse'
    ufw allow 8888/tcp comment 'Factory Web Panel'
    ufw allow 8080/tcp comment 'SearXNG'
    ufw allow 80/tcp comment 'Dify Web'
  fi
}

generate_secrets() {
  cd "${FACTORY_ROOT}"
  if [[ ! -f .env ]]; then
    cp .env.example .env
  fi

  set_env() {
    local key="$1" val="$2"
    if grep -q "^${key}=" .env; then
      sed -i "s|^${key}=.*|${key}=${val}|" .env
    else
      echo "${key}=${val}" >> .env
    fi
  }

  set_env "SECRET_KEY" "$(openssl rand -hex 32)"
  set_env "FACTORY_ROOT" "${FACTORY_ROOT}"
  set_env "GPU_VRAM_GB" "${GPU_VRAM_GB}"
  set_env "LANGFUSE_NEXTAUTH_SECRET" "$(openssl rand -hex 32)"
  set_env "LANGFUSE_SALT" "$(openssl rand -hex 16)"
  set_env "LANGFUSE_ENCRYPTION_KEY" "$(openssl rand -hex 32)"
  set_env "MCP_GATEWAY_API_KEY" "$(openssl rand -hex 24)"
  set_env "LANGFUSE_INIT_PROJECT_PUBLIC_KEY" "pk-lf-$(openssl rand -hex 16)"
  set_env "LANGFUSE_INIT_PROJECT_SECRET_KEY" "sk-lf-$(openssl rand -hex 16)"
  set_env "LANGFUSE_PUBLIC_KEY" "$(grep LANGFUSE_INIT_PROJECT_PUBLIC_KEY .env | cut -d= -f2)"
  set_env "LANGFUSE_SECRET_KEY" "$(grep LANGFUSE_INIT_PROJECT_SECRET_KEY .env | cut -d= -f2)"
  set_env "FACTORY_UI_PASSWORD" "${FACTORY_UI_PASSWORD:-HackathonPanel2026!}"

  if [[ "${GPU_VRAM_GB}" -ge 48 ]]; then
    set_env "OLLAMA_COPYWRITER_MODEL" "llama3.3:70b"
  else
    set_env "OLLAMA_COPYWRITER_MODEL" "gemma2:27b"
  fi
}

generate_nginx_certs() {
  local cert_dir="${FACTORY_ROOT}/config/nginx/certs"
  mkdir -p "${cert_dir}"
  if [[ ! -f "${cert_dir}/selfsigned.crt" ]]; then
    openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
      -keyout "${cert_dir}/selfsigned.key" \
      -out "${cert_dir}/selfsigned.crt" \
      -subj "/CN=hackathon-factory"
  fi
}

deploy_docker_stack() {
  log "Building and deploying Docker stack (Dify + MCP + Langfuse + Qdrant)..."
  cd "${FACTORY_ROOT}"
  generate_nginx_certs
  docker compose build mcp_gateway search_tool factory_ui
  docker compose pull
  docker compose up -d

  log "Waiting for core services..."
  for i in $(seq 1 120); do
    healthy=true
    curl -sf http://127.0.0.1:5001/health >/dev/null 2>&1 || healthy=false
    curl -sf http://127.0.0.1:8100/health >/dev/null 2>&1 || healthy=false
    curl -sf http://127.0.0.1:3000/api/public/health >/dev/null 2>&1 || healthy=false
    curl -sf http://127.0.0.1:8888/api/health >/dev/null 2>&1 || healthy=false
    if $healthy; then
      log "Core services healthy"
      return
    fi
    sleep 3
  done
  log "WARN: Some services may still be starting — check: docker compose ps"
}

install_orchestrator_venv() {
  log "Installing orchestrator Python dependencies..."
  python3 -m venv "${FACTORY_ROOT}/orchestrator/.venv"
  "${FACTORY_ROOT}/orchestrator/.venv/bin/pip" install --upgrade pip
  "${FACTORY_ROOT}/orchestrator/.venv/bin/pip" install -r "${FACTORY_ROOT}/orchestrator/requirements.txt"
}

create_systemd_services() {
  cat > /etc/systemd/system/hackathon-orchestrator.service <<EOF
[Unit]
Description=Hackathon Factory v3 Pipeline Orchestrator
After=ollama.service docker.service
Requires=ollama.service

[Service]
Type=simple
User=root
WorkingDirectory=${FACTORY_ROOT}/orchestrator
EnvironmentFile=${FACTORY_ROOT}/.env
Environment=FACTORY_ROOT=${FACTORY_ROOT}
Environment=OLLAMA_BASE_URL=http://127.0.0.1:11434
Environment=MCP_GATEWAY_URL=http://127.0.0.1:8100
Environment=LANGFUSE_HOST=http://127.0.0.1:3000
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
  local copywriter
  copywriter=$([[ "${GPU_VRAM_GB}" -ge 48 ]] && echo "llama3.3:70b" || echo "gemma2:27b")
  cat <<EOF

================================================================================
  HACKATHON FACTORY v3 — DEPLOYMENT COMPLETE
================================================================================
  Factory Root   : ${FACTORY_ROOT}
  Ollama API     : http://127.0.0.1:11434  (Docker: http://host.docker.internal:11434)
  Dify Web       : http://$(hostname -I | awk '{print $1}'):80
  Dify API       : http://127.0.0.1:5001
  MCP Gateway    : http://127.0.0.1:8100  (Filesystem + GitHub tools)
  Langfuse UI    : http://127.0.0.1:3000
  SearXNG        : http://127.0.0.1:8080
  Qdrant         : http://127.0.0.1:6333
  Sandbox        : http://127.0.0.1:8194
  Web Panel      : http://$(hostname -I | awk '{print $1}'):8888  ← ANA KULLANIM ARAYÜZÜ

  Models         : deepseek-r1:14b | qwen2.5-coder:32b | llama3.2-vision | ${copywriter} | nomic-embed-text
  Model Profile  : ${MODEL_PROFILE:-4090-quality}
  VRAM Policy    : OLLAMA_NUM_PARALLEL=1, OLLAMA_MAX_LOADED_MODELS=1

  Next Steps:
    1. Tarayıcıda Web Panel'i aç: http://<IP>:8888
    2. Görev açıklaması yaz, dosya yükle, "Görevi Başlat"a tıkla
    3. Langfuse'ta izle: http://<IP>:3000
    4. Detaylı rehber: ${FACTORY_ROOT}/DEPLOY_GUIDE_TR.md

================================================================================
EOF
}

main() {
  require_root
  mkdir -p "${LOG_DIR}"
  log "=== Hackathon Factory v3 Bootstrap START ==="
  detect_gpu
  install_base_packages
  install_docker
  install_nvidia_container_toolkit
  create_factory_layout
  install_ollama
  pull_model_stack
  configure_network_routing
  generate_secrets
  install_orchestrator_venv
  deploy_docker_stack
  create_systemd_services
  print_summary
  log "=== Hackathon Factory v3 Bootstrap COMPLETE ==="
}

main "$@"
