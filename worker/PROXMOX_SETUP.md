# Freight Bot Rooms on Proxmox

This worker runs in **simulation only**. It uses synthetic JPEG previews and never logs in to Outlook, TruckStop, or KOF. Approval completes the simulation; it does not send mail or save an external draft. Get explicit approval from your IT team and the account owner before connecting a real mailbox, browser session, or third-party service. Do not use a VM to bypass IT restrictions.

1. On the Proxmox host, confirm installed RAM with `free -h` and SSD capacity with `pvesm status`. The three k3s VMs already have 11 GB allocated. Start with one Ubuntu 24.04 VM (2 vCPU, 4 GB RAM, 30 GB SSD) after confirming headroom; upgrade to 32 GB if the host only has 16 GB and there is not enough RAM for the cluster and VM. Create the VM manually or in **separate Terraform state**, outside `kubernetes-homelab`'s state. Do not apply that existing Terraform plan: it can replace VMs 801–803. Leave the 1 TB `/mnt/bulk` NFS/backup disk untouched. No Kubernetes, Windows license, or Mac mini is needed for the simulation.
2. Deploy the app through its usual infrastructure and apply its Alembic migration. Set a strong, dedicated `WORKER_API_KEY` on the backend. The key is required in every environment. A remote worker should use the app's HTTPS address. Use synthetic task data during the pilot.
3. In the Ubuntu guest, copy this repo's `worker/` directory to `/opt/freight-worker` and run from there:

   ```sh
   sudo apt install python3-venv
   sudo useradd --system --user-group --no-create-home freight-worker
   sudo python3 -m venv .venv
   sudo .venv/bin/pip install -r requirements.txt
   sudo install -m 0600 .env.example /etc/freight-worker.env
   sudoedit /etc/freight-worker.env
   sudo install -m 0644 freight-worker.service /etc/systemd/system/freight-worker.service
   sudo systemctl daemon-reload
   sudo systemctl enable --now freight-worker
   sudo journalctl -u freight-worker -f
   ```

   Set `FREIGHT_API_URL`, the matching key, and a unique worker ID and name. Leave `FREIGHT_VNC_URL` empty unless you already have an authorized, authenticated HTTPS console reachable only by operators; never expose a raw VNC port or put credentials in the URL.
4. Open **Operate → Bot Rooms**. The worker should appear in Idle Lounge. Queue a sample task with approval enabled, check the room preview and draft, then approve and verify it completes. You can run another VM with its own worker ID to process unclaimed work. Running and approved tasks stay assigned to their original worker, which can resume them after a restart with the same worker ID. They do not fail over automatically to a different worker.

For a local development server, configure the same `WORKER_API_KEY` in the backend and worker shell environments, then run `python -m pip install -r worker/requirements.txt` in a virtualenv and `python worker/agent.py --dry-run` from the repo root without systemd.
