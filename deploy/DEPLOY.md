# Deploy 24/7 on Azure for Students (one B1ms VM)

**Azure for Students** gives a $100 credit for 12 months with no credit card; you sign up with your
university email. The whole stack runs on one **B1ms** VM (1 vCPU, 2 GB RAM). B1ms is not in the
free VM allowance, so it is paid from the credit, which lasts roughly 6 months; check
*Cost Management* in the portal for the real burn rate. When the credit runs out the subscription
is **disabled**, never charged to you.

Tested under a 2 GB memory and 1 CPU limit: all 9 containers ran with about **940 MB** in use and no
out-of-memory kills, ML predictions refreshed in 3 s, the dashboard and API were served over HTTPS
by Caddy, and n8n delivered the health and ingestion alerts. The test did not include the operating
system's own memory, so step 3 adds a 2 GB swap file.

What ends up public:

| URL | What |
| :--- | :--- |
| `https://<ip>.sslip.io` | Grafana dashboard, anonymous read-only |
| `https://api.<ip>.sslip.io/docs` | REST API (read-only) |

`sslip.io` is a free DNS service: `20.0.0.10.sslip.io` resolves to `20.0.0.10`, so Caddy gets a free
Let's Encrypt certificate without a domain. RabbitMQ, n8n and PostgreSQL listen on `127.0.0.1` only
and are reached through an SSH tunnel.

## 1. Activate Azure for Students

Go to <https://azure.microsoft.com/free/students/> and sign up with your **university email**.
No card is asked for.

Microsoft may delete VMs in a subscription that is inactive for 90 days, so log in to the portal at
least every two months.

## 2. Create the VM

Portal → *Virtual machines* → *Create* → *Azure virtual machine*:

- Region: **Southeast Asia** (Singapore, closest to KL)
- Image: **Ubuntu Server 24.04 LTS** (x64)
- Size: **B1ms** (1 vCPU, 2 GiB)
- Authentication: **SSH public key**, username `azureuser`
- Inbound ports: allow **SSH (22), HTTP (80), HTTPS (443)**. Nothing else.
- Disk: default OS disk

After it is created, note the **public IP address** (VM → Overview).

## 3. Swap and Docker

```bash
ssh azureuser@<ip>

sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab

curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker azureuser
exit   # log in again so the docker group applies
```

## 4. Get the code

The repository is private, so clone with a GitHub fine-grained token that has read-only *Contents*
access to this one repository (GitHub → Settings → Developer settings → Fine-grained tokens):

```bash
ssh azureuser@<ip>
git clone https://<your-token>@github.com/siddiqrossli/open-solar-data-platform.git
cd open-solar-data-platform
cp .env.example .env
nano .env
```

## 5. Configure

Fill in `.env` (generate each password with `openssl rand -base64 24`):

```ini
COMPOSE_PROFILES=data,apps,public
POSTGRES_PASSWORD=...
RABBITMQ_PASSWORD=...
GRAFANA_ADMIN_PASSWORD=...
GRAFANA_DB_PASSWORD=...
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...
PUBLIC_HOST=<ip>.sslip.io
GRAFANA_ROOT_URL=https://<ip>.sslip.io
```

Leave the two-VM settings (`PRIVATE_BIND`, `POSTGRES_ADDR`, `PLATFORM_API_URL`, `GRAFANA_UPSTREAM`)
unset.

## 6. Start it

```bash
docker compose up -d --build
docker compose ps
```

The first start takes a few minutes on 1 vCPU. All services should be `Up`, and `n8n-import` should
show `Exited (0)` (it imports and activates the alert workflow, then stops).

## 7. Check it works

```bash
curl -s https://api.<ip>.sslip.io/api/v1/health
```

- `"status":"ok"` with `database`, `broker` and `ingestion` all `ok` (ingestion turns `ok` about a
  minute after start, once the first Open-Meteo poll has been consumed).
- Open `https://<ip>.sslip.io` in a private browser window: the dashboard loads without logging in.
- Telegram: you get a message the first hour a forecast risk exists, and a CRITICAL message if the
  platform is unhealthy. To force a test, run `docker compose stop consumer`, wait for the next full
  hour, then `docker compose start consumer`.

## 8. Private consoles (n8n, RabbitMQ)

```bash
ssh -L 5678:localhost:5678 -L 15672:localhost:15672 azureuser@<ip>
```

Then open `http://localhost:5678` (create the n8n owner account on first visit) or
`http://localhost:15672` (RabbitMQ). Grafana admin: log in at the public URL with `admin` /
`GRAFANA_ADMIN_PASSWORD`.

## 9. Updating

```bash
cd open-solar-data-platform
git pull
docker compose up -d --build
```

## Limits to know

- **Credit:** B1ms, its disk and the public IP are paid from the $100 credit. Set a budget alert
  under *Cost Management → Budgets* so you get an email before it runs out.
- **Open-Meteo** free API: non-commercial use only, 10,000 calls/day, no uptime guarantee, data under
  CC BY 4.0 (credit "Weather data by Open-Meteo.com"). This platform uses about 1,450 calls/day.
- **Alerts run on the same VM.** If the VM goes down, n8n cannot report it. A free external uptime
  monitor pointed at `https://api.<ip>.sslip.io/api/v1/health` covers that case.
