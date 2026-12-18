# Deploy to an Azure VM (vm-cg-ashu)

The whole system (9 services + the ELK monitoring stack) runs on one Ubuntu VM with Docker Compose. Caddy adds HTTPS with an automatic Let's Encrypt certificate.

| URL | What | Login |
|---|---|---|
| `https://codeguardian-ashu.eastus.cloudapp.azure.com/` | web app, API, presentation (`/ui/presentation.html`) | `UI_USER` (first `FEEDBACK_REVIEWERS`) / `VM_UI_PASSWORD` from your local `.env` |
| `https://…/webhooks/github` | GitHub App webhook (HMAC verified; no login) | — |
| `https://…:8443/` | Kibana (7 dashboards, APM, Discover; 15 alerts via ElastAlert2) | `elastic` / `ELASTIC_PASSWORD`, or read-only `viewer` / `KIBANA_VIEWER_PASSWORD` |

**Security model:**
- Only ports 80, 443 and 8443 are open to the internet. SSH (22) is open to the admin's IP only.
- Every service port is bound to 127.0.0.1 on the VM.
- Caddy sets `X-User` from the authenticated login, so the app's reviewer checks can't be spoofed.
- The webhook route is protected by its HMAC signature.

## Create the VM (once)

```bash
ssh-keygen -t ed25519 -N "" -C vm-cg-ashu -f ~/.ssh/cg_ashu_vm
az vm create -g Azure -n vm-cg-ashu -l eastus --image Canonical:ubuntu-24_04-lts:server:latest \
  --size Standard_D4s_v4 --admin-username azureuser --authentication-type ssh \
  --ssh-key-values ~/.ssh/cg_ashu_vm.pub --public-ip-sku Standard --public-ip-address vm-cg-ashu-ip \
  --public-ip-address-dns-name codeguardian-ashu --nsg vm-cg-ashu-nsg --nsg-rule NONE \
  --os-disk-name vm-cg-ashu-osdisk --os-disk-size-gb 64 --tags app=codeguardian owner=ashu
az network nsg rule create -g Azure --nsg-name vm-cg-ashu-nsg -n allow-ssh-admin --priority 100 \
  --access Allow --protocol Tcp --direction Inbound --source-address-prefixes <your-ip>/32 --destination-port-ranges 22
az network nsg rule create -g Azure --nsg-name vm-cg-ashu-nsg -n allow-web --priority 110 \
  --access Allow --protocol Tcp --direction Inbound --source-address-prefixes Internet --destination-port-ranges 80 443 8443
```

(East US had no quota for DSv5, so D4s_v4 is used: 4 vCPU, 16 GB.)

## Deploy or update

```bash
bash infra/bootstrap_daily.sh     # Azure AI, Search, Cosmos, Storage exist (deleted nightly)
git commit ...                    # only committed code is deployed
bash deploy/vm/deploy_vm.sh
```

## Operate

```bash
ssh -i ~/.ssh/cg_ashu_vm azureuser@codeguardian-ashu.eastus.cloudapp.azure.com
cd codeguardian && sudo docker compose -f docker-compose.yml -f deploy/vm/docker-compose.vm.yml ps
```

To run the end-to-end check against the VM, tunnel its local ports (stop the local stack first):

```bash
ssh -i ~/.ssh/cg_ashu_vm -N -L 8080:127.0.0.1:8080 -L 8201:127.0.0.1:8201 ... azureuser@codeguardian-ashu.eastus.cloudapp.azure.com
```

To save cost when the VM isn't needed: `az vm deallocate -g Azure -n vm-cg-ashu` (start again with `az vm start`). After a restart the containers come back automatically (`restart: unless-stopped`).
