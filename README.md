# DAPX-Unified Replication Manager

**DAPX-Unified** (DA-PXREPL, "DA-REPL" in the UI) is a web console that puts backup, replication and restore of a Proxmox VE infrastructure, plus the copies of NAS file shares, under a single dashboard. It runs as an appliance (one LXC per site), talks to the nodes over SSH and installs nothing on Proxmox or PBS hosts.

## 🚀 What it does

### Virtual machines
*   **VM replication (ZFS)**: copies the disks of a VM to another node with `Sanoid`/`Syncoid`, on a schedule. The job belongs to the VM and follows it when it moves inside the cluster. Several VMs can be replicated together as a **batch**.
*   **Copies on the destination**: each job keeps a number of older copies; from any of them you can **start a test VM** (clone, new uuid, network detached) or **roll the replica back** to that point.
*   **Return to the original**: after running on the replica, bring the data back to the original VM with a short stop; the old disk is renamed, never deleted.
*   **Native Proxmox replication (`pvesr`)**: existing jobs are listed and can be imported.
*   **VM snapshots**: scheduled creation and rotation; replicas and templates are skipped.
*   **Migration**: move or copy a VM between nodes and storages.
*   BTRFS `send/receive` replication is still experimental.

### Proxmox Backup Server
*   **Backup jobs**: the product **creates backups itself**: a job per VM, on a schedule or on demand, runs `vzdump` on the node towards a PBS storage and keeps the log of every run.
*   **Recovery jobs** (replica through PBS): backup of a VM to PBS followed by an automatic restore on another node; backup-only and restore-only runs are available.
*   **Restore**: guided restore of a VM from the backups found on PBS.
*   **Status of the PBS servers**: jobs, tasks and datastore space are read every 15 minutes (read-only, no token), with daily history. The `vzdump` jobs defined in Proxmox itself are shown read-only.
*   **Warnings**: failed tasks, datastore above 85%, datastore expected to fill within 60 days, garbage collection not running.

### File shares (NAS)
*   **Sources**: Synology, QNAP, Windows SMB shares, Linux. **Destinations**: another NAS (rsync, WORM snapshots on QNAP) or an **S3-compatible bucket** (Wasabi, IDrive e2, MinIO, RustFS…) through rclone.
*   **Immutable copies on S3**: uses bucket versioning and Object Lock; default lock period and expiry of old versions are set from the endpoint.
*   **Restore from the bucket**: browse folders, files and versions; restore a folder or a single file, as it is now or as it was at a date. It is always a copy: nothing is deleted on the NAS or in the bucket.
*   **Run report**: every run ends with a readable report (copied, not copied and why, excluded by rule).
*   **S3 not answering**: the job waits and resumes by itself instead of failing.

### Hosts and cluster
*   **Host backup**: scheduled backup of the host configuration (`/etc`, network, …).
*   **Cluster view**: node health and resources, HA, network traffic of nodes and VMs.
*   **Dashboard**: outcome of every job over the last 14 days, nodes, VMs, storage.

### Operations and security
*   **Notifications** by e-mail, **remote syslog** (e.g. towards Wazuh), `/api/health` for external monitoring.
*   **Scheduler**: heartbeat, timeout on every check, optional catch-up at start of the runs missed while the appliance was off.
*   **Access**: local users or Proxmox VE realms, three roles (`admin`, `operator`, `viewer`), optional **two-step verification (2FA)** per user. Permissions are enforced by the backend.
*   **Interface** in Italian and English; states are shown with a sign as well as a colour (✓ ▲ ✕ ●).

### Known limits
*   Files are not encrypted by the product before leaving for S3.
*   The destination of a file-replication job cannot be changed from the UI.
*   A copy that fills the destination disk is not stopped or announced in advance.

## 📁 Repository layout

Single active project: **`dapx-unified/`** (this repo). The sibling folder `dapx-backandrepl/` on disk, if present, is **legacy and not part of git**.

| Path | Role |
|------|------|
| `backend/` | FastAPI app, services, tests |
| `backend/scripts/` | Runtime scripts invoked by API (SSL, diagnostics) |
| `frontend/` | Vue 3 SPA (`src/` + prebuilt `dist/` for deploy) |
| `scripts/` | Ops: catch-up, DB maintenance, production cleanup |
| `scripts/dev/` | Local development (`run_dev.py`) |

See `scripts/README.md` for details.

## 📋 Prerequisites

*   **Typical deploy**: a **Proxmox VE** host where you run `deploy_lxc.sh` once; it creates the LXC and invokes **`install.sh`** inside it (same script as a manual clone).
*   **Guest OS**: Debian 11/12 inside the container (created by `deploy_lxc.sh` or your template).
*   **Filesystem**: ZFS on managed nodes (recommended for full feature set).
*   **Dependencies**: Python 3.9+, SSH.

## 🛠️ Installation

There is **one** supported application installer: **`install.sh`** at the root of this repository (Python venv, dependencies, copies app under `/opt/dapx-unified`, systemd, SSH keys).

**Standard deploy:** create a new LXC on Proxmox, clone the repo into `/opt/dapx-unified`, then run that installer non-interactively—same command in every case.

### Recommended: wizard on Proxmox (creates CT + runs `install.sh`)

On the **Proxmox VE node** (SSH or console):

```bash
bash <(curl -s https://raw.githubusercontent.com/grandir66/DA-PXREPL/main/deploy_lxc.sh)
```

The wizard creates and starts the container, clones this repo to `/opt/dapx-unified` inside the CT, then runs **exactly** the standard installer:

```bash
NONINTERACTIVE=true ./install.sh --local
```

No separate “LXC installer”: it is the same `install.sh` as below. When the wizard finishes, open `https://<container-ip>` (new installs default to HTTPS on the standard port **443** with a self-signed certificate; the browser will warn about the cert — that's expected).

### Same installer on an existing Debian CT/VM

If you already have a guest, clone and run the **same** command as the wizard (or `./install.sh` alone for interactive prompts):

```bash
apt-get update && apt-get install -y git curl
git clone https://github.com/grandir66/DA-PXREPL.git /opt/dapx-unified
cd /opt/dapx-unified
chmod +x install.sh
NONINTERACTIVE=true ./install.sh --local
```

- **`NONINTERACTIVE=true`**: no prompts (wizard uses this too).
- **`--local`**: install from the files in this clone under `/opt/dapx-unified`.
- **`--reset`** *(optional)*: wipe the local DB and secret before installing, so the first page is the **Initial Setup** (create admin user). Useful when reinstalling on a CT that already had users. Example: `NONINTERACTIVE=true ./install.sh --reset --local`.

**Inside LXC:** `pveversion` is usually absent—*“Proxmox VE non rilevato”* from `install.sh` is normal for a CT.

Interactive: `./install.sh` with no arguments. Options: `./install.sh --help`.

### Access the Interface
Once installed, the web interface is available at:

```
https://<YOUR-SERVER-IP>
```

*   **Port**: 443 (HTTPS, default for new installs — self-signed certificate; upgrades keep their existing port, e.g. 8420)
*   **Credentials**: on a new install the first page creates the admin user; afterwards sign in with a local user or with a Proxmox VE realm (e.g. `root@pam`). Two-step verification can be turned on per user.

## 📂 Project Structure

*   **/backend**: FastAPI (Python) application handling core logic, API, and system interactions.
*   **/frontend**: Vue 3 + TypeScript application providing the modern web interface.
*   **install.sh**: Automated deployment script.
*   **update.sh**: Utility to pull changes and update the installation.

## 🔄 Updates

To update an existing installation to the latest version:

```bash
cd /opt/dapx-unified
./update.sh
```

## ⚠️ Important Notes

*   **SSH Keys**: The installer generates an SSH key for the `root` user (or the service user). You must install this public key (`/root/.ssh/id_rsa.pub`) on all target Proxmox nodes you wish to manage.
*   **ZFS Datasets**: Ensure your target ZFS datasets are created and accessible before configuring replication jobs.
*   **Scheduler liveness**: every scheduler check has a timeout, the loop heartbeats, and `/api/health` returns 503 `degraded` with `scheduler: stale` when no round completed in ten minutes — point your monitoring at it. See [`docs/vita-dello-scheduler.md`](docs/vita-dello-scheduler.md).
*   **The job follows the VM**: if a VM migrates inside the cluster (by hand or HA), the replica job runs from the node where the VM is now; after a *live* migration the target has no common snapshots and a full replica is asked for explicitly — see [`docs/il-job-segue-la-vm.md`](docs/il-job-segue-la-vm.md).
*   **Replica identity**: a registered replica never carries the source VM's SMBIOS uuid (Veeam would drop the source from backup); how it is derived, how to activate DR, and the duplicate-uuid check are in [`docs/identita-replica.md`](docs/identita-replica.md).

---
*Developed for internal use and advanced Proxmox administration.*
