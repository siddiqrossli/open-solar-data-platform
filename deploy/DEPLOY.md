# Deploy for free, 24/7 (Oracle Cloud Always Free)

Cost: RM0. The whole stack (8 containers) measured about **1.1 GB RAM** in testing, so it fits the
Oracle Always Free Ampere A1 allowance (2 OCPU, 12 GB RAM, 200 GB disk, 10 TB/month outbound since
15 June 2026). The 1 GB "micro" VMs (Oracle E2.1.Micro, Google e2-micro) are too small.

What ends up public:

| URL | What |
| :--- | :--- |
| `https://<ip>.sslip.io` | Grafana dashboard, anonymous read-only |
| `https://api.<ip>.sslip.io/docs` | REST API (read-only) |

RabbitMQ, n8n and PostgreSQL stay on `127.0.0.1` and are reached only through an SSH tunnel.
`sslip.io` is a free DNS service: `203.0.113.10.sslip.io` resolves to `203.0.113.10`, so Caddy can get
a free Let's Encrypt certificate without buying a domain.

## 1. Create the Oracle account and VM

1. Sign up at <https://www.oracle.com/cloud/free/>. A credit or debit card is needed to verify identity;
   Always Free resources are not charged. Pick **Singapore** as the home region (closest to KL; it
   cannot be changed later).
2. *Compute → Instances → Create instance*:
   - Image: **Canonical Ubuntu 24.04** (aarch64)
   - Shape: **VM.Standard.A1.Flex**, **2 OCPU, 12 GB**
   - Networking: create a VCN with a public subnet, assign a public IPv4 address
   - SSH keys: upload your public key (or download the generated private key)
   - Boot volume: default 50 GB
   If it says *Out of capacity*, try another availability domain or retry later; this is common for A1.
3. Note the **public IP**.
4. Open the web ports: *Networking → Virtual cloud networks → your VCN → Security Lists → Default* →
   add two ingress rules, source `0.0.0.0/0`, TCP, destination ports `80` and `443`.
   Do **not** open 5432, 5672, 5678 or 15672.

### Keep the VM from being reclaimed

Oracle may reclaim an Always Free VM that is idle for 7 days (95th-percentile CPU, network **and**
memory all under 20%). This stack is mostly idle, so it is at risk. The usual fix is to upgrade the
account to **Pay As You Go** (*Billing → Upgrade*): Always Free resources stay free on paid accounts.
Many users report PAYG instances are not reclaimed, but Oracle's docs do not say so explicitly, so
confirm with Oracle Support if it matters. If you upgrade, set a budget alert of 1 (any currency)
under *Billing → Budgets* so you are emailed if anything ever costs money.

## 2. Install Docker

```bash
ssh ubuntu@<ip>
sudo apt-get update && sudo apt-get -y upgrade
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu
exit   # log in again so the docker group applies
```

## 3. Get the code and configure it

The repository is private, so clone with a GitHub fine-grained token that has read-only
*Contents* access to this one repository (GitHub → Settings → Developer settings → Fine-grained tokens):

```bash
ssh ubuntu@<ip>
git clone https://<your-token>@github.com/siddiqrossli/open-solar-data-platform.git
cd open-solar-data-platform
cp .env.example .env
nano .env
```

Fill in `.env` (generate each password with `openssl rand -base64 24`):

```ini
POSTGRES_PASSWORD=...
RABBITMQ_PASSWORD=...
GRAFANA_ADMIN_PASSWORD=...
GRAFANA_DB_PASSWORD=...
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...
PUBLIC_HOST=<ip>.sslip.io
GRAFANA_ROOT_URL=https://<ip>.sslip.io
```

## 4. Start it

```bash
docker compose --profile public up -d --build
docker compose ps
```

All services should be `Up` and `n8n-import` should show `Exited (0)` (it imports and activates the
alert workflow, then stops).

## 5. Check it works

```bash
curl -s https://api.<ip>.sslip.io/api/v1/health
```

- `"status":"ok"` with `database`, `broker` and `ingestion` all `ok` (ingestion turns `ok` about a
  minute after start, once the first Open-Meteo poll has been consumed).
- Open `https://<ip>.sslip.io` in a private browser window: the dashboard loads without logging in.
- Telegram: you get a message the first hour a forecast risk exists, and a CRITICAL message if the
  platform is unhealthy. To force a test, stop the consumer for 15 minutes
  (`docker compose stop consumer`) and wait for the next hourly run, then `docker compose start consumer`.

## 6. Private consoles (n8n, RabbitMQ)

```bash
ssh -L 5678:localhost:5678 -L 15672:localhost:15672 -L 3001:localhost:3001 ubuntu@<ip>
```

Then open `http://localhost:5678` (create the n8n owner account on first visit),
`http://localhost:15672` (RabbitMQ) and `http://localhost:3001` (Grafana admin login).

## 7. Updating

```bash
cd open-solar-data-platform
git pull
docker compose --profile public up -d --build
```

## Limits to know

- **Open-Meteo** free API: non-commercial use only, 10,000 calls/day, no uptime guarantee, data under
  CC BY 4.0 (credit "Weather data by Open-Meteo.com"). This platform uses about 1,450 calls/day.
- **Alerts run on the same VM.** If the whole VM goes down, n8n cannot report it. A free external
  uptime monitor pointed at `https://api.<ip>.sslip.io/api/v1/health` covers that case.
