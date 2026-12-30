---
name: tailscale-deploy
description: Step-by-step recipe for GitHub Actions CI gating (ruff + frontend build), tailscale/github-action SSH deploy to meeks@100.70.66.15, host.docker.internal:11434 Ollama routing, persistent PostgreSQL data, and Tailscale-only FastAPI binding.
---

# Tailscale Deploy Skill

This skill provides a step-by-step recipe for deploying the micro-allocator application via Tailscale SSH access.

## GitHub Actions CI Pipeline

1. Run the ruff gate + the frontend build on every push to main branch (§12.7zzz21 — the pytest step died with the scorched-earth sweep; the BDD scenario loop + the prod smoke replaced it)
2. Only allow deployment if the gates pass
3. Set up environment variables for deployment

## SSH Deployment Process

1. Deploy to `meeks@100.70.66.15` via Tailscale SSH
2. Execute deployment command:
   ```
   wsl -d Ubuntu -- sh -c 'cd ~/micro-allocator && git fetch origin && git reset --hard origin/main && IMAGE_TAG=$(git rev-parse --short HEAD) docker compose -f docker-compose.prod.yml up --build -d'
   ```

## Ollama Configuration

1. Route Ollama requests to `host.docker.internal:11434`
2. Ensure proper network configuration for container access
3. Validate Ollama availability during deployment

## Data Persistence

1. Mount `./data` directory as persistent storage
2. Ensure all data is preserved across deployments
3. Validate data integrity after deployment

## FastAPI Binding

1. Bind the FastAPI application to the Tailscale-only host/address
2. Use `100.70.66.15:8000` for the accessible endpoint
3. Ensure secure Tailscale network access only