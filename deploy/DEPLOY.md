# Deploy for free, 24/7 (Azure for Students, two small VMs)

Cost: RM0, no credit card. **Azure for Students** gives a $100 credit for 12 months and, for those
12 months, 750 free hours a month each of the B1s, B2pts v2 (Arm) and B2ats v2 (AMD) Linux VMs.
750 hours covers one VM running all month, so two different free sizes run 24/7 for free.
You sign up with your university email instead of a card.

Each free VM has 1 GB of RAM, and the whole stack needs about 1.1 GB, so it is split in two
(Compose profiles in `docker-compose.yml`):

| VM | Size | Runs | Measured RAM (containers) |
| :--- | :--- | :--- | :--- |
| `solar-data` | B2ats v2 (AMD, 2 vCPU, 1 GB), public IP | postgres, rabbitmq, worker, consumer, api, caddy | ~330 MB |
| `solar-apps` | B2pts v2 (Arm, 2 vCPU, 1 GB), no public IP | grafana, n8n | ~600 MB |

Each half was tested inside a 1 GB memory limit with no out-of-memory kills, and n8n on the apps
VM sent health alerts by calling the API on the data VM. The test did not include the operating
system's own memory, so step 3 adds a 2 GB swap file to both VMs.

What ends up public (both through Caddy on `solar-data`):

| URL | What |
| :--- | :--- |
| `https://<ip>.sslip.io` | Grafana dashboard, anonymous read-only |
| `https://api.<ip>.sslip.io/docs` | REST API (read-only) |

`sslip.io` is a free DNS service: `20.0.0.10.sslip.io` resolves to `20.0.0.10`, so Caddy gets a free
Let's Encrypt certificate without a domain. Everything else is reachable only inside the private
network or through SSH.

## 1. Activate Azure for Students

1. Go to <https://azure.microsoft.com/free/students/> and sign up with your **university email**.
   No card is asked for.
2. In the Azure portal, open **Free services**. Creating the VMs from there keeps you on the
   free-eligible sizes and disks.

Good to know:
- Anything outside the free allowance (for example the public IP address) is paid from the $100
  credit, not by you. When the credit or the 12 months run out, the subscription is **disabled**,
  not charged.
- Microsoft may delete VMs in a subscription that is inactive for 90 days. Log in to the portal at
  least every two months.

## 2. Create the two VMs

Create both in the **same resource group and the same virtual network** (pick **Southeast Asia**,
Singapore, the closest region to KL), image **Ubuntu Server 24.04 LTS**, authentication **SSH public key**,
username `azureuser`.

1. `solar-data`: size **B2ats v2** (x64 image), **with** a public IP. Inbound ports: allow
   **SSH (22), HTTP (80), HTTPS (443)**. Nothing else.
2. `solar-apps`: size **B2pts v2** (Arm64 image), **no public IP**, no inbound ports. It is reached
   only from `solar-data`.

Note each VM's **private IP** (VM → Networking), for example `10.0.0.4` (data) and `10.0.0.5` (apps),
and the **public IP** of `solar-data`. The default network rules already let the two VMs talk to
each other privately.

To reach the apps VM, jump through the data VM:

```bash
ssh azureuser@<data-public-ip>
ssh -J azureuser@<data-public-ip> azureuser@<apps-private-ip>
```

## 3. On both VMs: swap and Docker

```bash
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab

curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker azureuser
exit   # log in again so the docker group applies
```

## 4. On both VMs: get the code

The repository is private, so clone with a GitHub fine-grained token that has read-only *Contents*
access to this one repository (GitHub → Settings → Developer settings → Fine-grained tokens):

```bash
git clone https://<your-token>@github.com/siddiqrossli/open-solar-data-platform.git
cd open-solar-data-platform
cp .env.example .env
```

Generate the passwords once (`openssl rand -base64 24`) and use the **same values on both VMs**.

## 5. Configure and start `solar-data` first

`.env` on `solar-data` (replace the IPs with yours):

```ini
COMPOSE_PROFILES=data,public
POSTGRES_PASSWORD=...
RABBITMQ_PASSWORD=...
GRAFANA_DB_PASSWORD=...
GRAFANA_ADMIN_PASSWORD=...
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...
PUBLIC_HOST=<data-public-ip>.sslip.io
PRIVATE_BIND=10.0.0.4
GRAFANA_UPSTREAM=10.0.0.5:3001
```

```bash
docker compose up -d --build
docker compose ps
```

## 6. Configure and start `solar-apps`

`.env` on `solar-apps`:

```ini
COMPOSE_PROFILES=apps
POSTGRES_PASSWORD=...
RABBITMQ_PASSWORD=...
GRAFANA_DB_PASSWORD=...
GRAFANA_ADMIN_PASSWORD=...
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...
GRAFANA_ROOT_URL=https://<data-public-ip>.sslip.io
PRIVATE_BIND=10.0.0.5
POSTGRES_ADDR=10.0.0.4:5432
PLATFORM_API_URL=http://10.0.0.4:8000
```

```bash
docker compose up -d
docker compose ps
```

`n8n-import` should show `Exited (0)`: it imports and activates the alert workflow, then stops.

## 7. Check it works

```bash
curl -s https://api.<data-public-ip>.sslip.io/api/v1/health
```

- `"status":"ok"` with `database`, `broker` and `ingestion` all `ok` (ingestion turns `ok` about a
  minute after start, once the first Open-Meteo poll has been consumed).
- Open `https://<data-public-ip>.sslip.io` in a private browser window: the dashboard loads without
  logging in.
- Telegram: you get a message the first hour a forecast risk exists, and a CRITICAL message if the
  platform is unhealthy. To force a test, on `solar-data` run `docker compose stop consumer`, wait
  for the next full hour, then `docker compose start consumer`.

## 8. Private consoles (n8n, RabbitMQ, Grafana admin)

```bash
ssh -L 15672:localhost:15672 azureuser@<data-public-ip>                                   # RabbitMQ
ssh -J azureuser@<data-public-ip> -L 5678:localhost:5678 azureuser@<apps-private-ip>     # n8n
```

Then open `http://localhost:15672` (RabbitMQ) or `http://localhost:5678` (create the n8n owner
account on first visit). Grafana admin: log in at the public URL with `admin` /
`GRAFANA_ADMIN_PASSWORD`.

## 9. Updating

On each VM:

```bash
cd open-solar-data-platform
git pull
docker compose up -d --build
```

## Limits to know

- **Open-Meteo** free API: non-commercial use only, 10,000 calls/day, no uptime guarantee, data under
  CC BY 4.0 (credit "Weather data by Open-Meteo.com"). This platform uses about 1,450 calls/day.
- **Alerts run on the apps VM.** If that VM goes down, n8n cannot report it. A free external uptime
  monitor pointed at `https://api.<data-public-ip>.sslip.io/api/v1/health` covers the data VM; check
  the apps VM by opening the dashboard.
- **After 12 months** the free VM hours end. Check in the portal whether your Azure for Students
  subscription can be renewed while you are still a student.
