# proxblox

![Proxmox VE](https://img.shields.io/badge/Proxmox-VE-E57000?logo=proxmox&logoColor=white)
![OpenTofu](https://img.shields.io/badge/OpenTofu-IaC-FFDA18?logo=opentofu&logoColor=black)
![Infoblox](https://img.shields.io/badge/Infoblox-NIOS--X-0F6EB4)
![Runs on](https://img.shields.io/badge/runs%20on-macOS%20%7C%20Linux%20%7C%20WSL2-555)
![Tests](https://img.shields.io/badge/tests-.%2Fniosx%20test-2EA44F)

One command builds a NIOS-X On-Prem VM on Proxmox. The VM registers itself with
the Infoblox Portal, gets renamed to `<you>-<vmid>`, and starts the services you
pick. It takes 10 to 15 minutes and you never log in to a console.

## Commands

| Command | What it does |
|---------|--------------|
| `./niosx deploy` | Build a VM, join it to the Portal, start services |
| `./niosx add <vmid> <name> <services>` | Add services to a host you already have |
| `./niosx ready [vmid]` | Check the demo before a meeting |
| `./niosx show [vmid]` | Print an offline walk through the demo |
| `./niosx demo plan --name <call> --region <region> [--vmid N]` | List what a demo build would make. It makes nothing |
| `./niosx demo build --name <call> --region <region> [--vmid N]` | Build the demo: a site, an address block and DNS names. `--vmid` names a server you built, to prove the names answer |
| `./niosx demo clear --run <run-id> --dry-run` | Show what clearing that demo would remove |
| `./niosx demo status` | List the demos you have not cleared |
| `./niosx end --run <run-id> --dry-run` | Show what undoing a demo and every job that belongs to it would remove |
| `./niosx zone plan --zone <name> --to-zone <name> [--to-view V]` | List what copying a DNS zone would add, in the same account. It adds nothing |
| `./niosx zone copy ... --check <sum>` | Copy the records the plan listed. It only adds |
| `./niosx zone retire-plan --run <copy-id> --action disable` | Check whether the old zone can be turned off or use `delete` to check removing it |
| `./niosx zone retire --run <copy-id> --action disable --check <sum> --word disable` | Turn off the original after checking both zones again |
| `./niosx retag plan --space lab --tag Team --value west --under 192.0.2.0/24` | Show old and new values on matching address blocks |
| `./niosx move plan --from old-server --to new-server [--subnet 192.0.2.0/24]` | List the networks and DHCP ranges that would move to another DHCP server or HA pair |
| `./niosx office plan --name Dallas --server <host> --network 192.0.2.0/24 --zone dallas.example.com` | Show the network, DHCP range and DNS zone a branch office would get on one of your hosts |
| `./niosx old --json` | Show when each of your hosts was last connected and what uses it |
| `./niosx zone clear --run <run-id> --dry-run` | Show what clearing that copy would remove |
| `./niosx bulk plan --file <name>.csv` | Check every row of `changes/<name>.csv` and list what it adds. It adds nothing |
| `./niosx bulk apply --file <name>.csv --check <sum>` | Add the rows the plan listed |
| `./niosx one plan --kind record --where example.com --name web --type A --value 192.0.2.20` | Check one DNS record, reservation or address block without a CSV |
| `./niosx one apply ... --check <sum>` | Add the item the plan listed |
| `./niosx network plan --space lab --address 192.0.2.0/24 --name branch` | Check a subnet or address block |
| `./niosx lists plan --name sites --action block --domains example.com` | Check domains to add to your own block or allow list |
| `./niosx compare --space alex-branch [--template Europe] [--json]` | Show how a site differs from a regional demo template |
| `./niosx runs --json` | List jobs you can undo, newest first |
| `./niosx list` | Compare your VMs, the Portal and Terraform |
| `./niosx check [vmid] [--finish]` | Pick up nodes you built with `--no-wait` |
| `./niosx teardown <vmid> --dry-run` | Show what a teardown would remove |
| `./niosx test` | Run the test suite. It contacts no host and no tenant |

## Quick start

1. Download the NIOS-X On-Prem qcow2 image from the Infoblox Portal. Then install `ssh`, `rsync`, `curl`, `python3` and [OpenTofu](https://opentofu.org):
   ```bash
   # on a Mac, install OpenTofu with Homebrew (Linux and WSL2: see the Windows section below)
   brew install opentofu
   ```
2. Copy the settings file and fill in `OWNER`, `PVE`, `IMG`, `POOL` and `BRIDGE`:
   ```bash
   # make your own copy of the settings file, then open it to edit
   cp config.env.example config.env && nano config.env
   ```
3. Save your join token (Portal: System > Administration > Join Tokens):
   ```bash
   # make a private folder for the token
   mkdir -p ~/.config/niosx
   # write the token into a file (paste yours in place of PASTE-JOIN-TOKEN.ibjt)
   printf '%s\n' 'PASTE-JOIN-TOKEN.ibjt' > ~/.config/niosx/jointoken
   # let only you read the file
   chmod 600 ~/.config/niosx/jointoken
   ```
4. Save your API key (Portal: your name, top right > API Keys):
   ```bash
   # make your own copy of the secrets file
   cp terraform/secrets.auto.tfvars.example terraform/secrets.auto.tfvars
   # open it and paste your key: infoblox_api_key = "PASTE-API-KEY"
   nano terraform/secrets.auto.tfvars
   ```
5. Set up Terraform once, then deploy:
   ```bash
   # download the Infoblox plugin Terraform needs (one time only)
   cd terraform && tofu init && cd ..
   # build the VM, join it to the Portal, start services
   ./niosx deploy
   ```

When it finishes, the host shows up in the Portal under Infrastructure > Hosts
as `<you>-<vmid>`.

## What you need

| Where | Needs |
|-------|-------|
| Your machine | `ssh`, `rsync`, `curl`, `python3`, `tofu`. Windows users need WSL2 (see below) |
| Proxmox host | Your own SSH login with passwordless `sudo` (see below), `genisoimage`, and a storage named `local` that holds ISOs |
| VM storage | A `zfspool` or `lvmthin` storage. `dir` and NFS storage do not work |
| Network | DHCP on the bridge, and outbound port 443 from the VM to csp.infoblox.com |

<details>
<summary><b>Proxmox login: use your own user, not root</b></summary>

Set `PVE` in `config.env` to your own login, for example `PVE="jsmith@pve1"`.
The scripts run each Proxmox command through `sudo -n`, so the login needs
passwordless sudo. `PVE="root@pve1"` still works and skips `sudo`, but a
personal login shows who did what in the host's logs.

What the login is used for:

| Needs | Why |
|-------|-----|
| `qm` | Create, import the disk, start, stop and destroy VMs |
| `genisoimage` | Build the join seed ISO |
| Write access to `/var/lib/vz/template/qcow` and `/var/lib/vz/template/iso` | Upload the qcow2 and store the seed ISO |
| Write access to `/etc/niosx` | Keep the VMID counter |
| Read access to `/etc/pve/qemu-server` | `./niosx list` reads VM configs |
| `rsync` | Copy the qcow2 to the host |

A Proxmox admin creates the login one time. The easiest place is the Proxmox
web UI: click the node, then Shell. Replace `jsmith` with your name and
`PASTE-YOUR-PUBLIC-KEY` with the output of `cat ~/.ssh/id_ed25519.pub` on your
machine:

```bash
# install sudo, plus the two tools the scripts use on the host
apt install -y sudo rsync genisoimage
# create the user, with no password (it logs in by SSH key only)
adduser --disabled-password --gecos "" jsmith
# let the user run admin commands without typing a password
echo 'jsmith ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/jsmith
# sudo ignores that file unless only root can change it
chmod 440 /etc/sudoers.d/jsmith
# make the user's private SSH folder
install -d -m 700 -o jsmith -g jsmith /home/jsmith/.ssh
# allow your key to log in as the user
echo 'PASTE-YOUR-PUBLIC-KEY' > /home/jsmith/.ssh/authorized_keys
# SSH ignores the key file unless only the user can read it
chown jsmith:jsmith /home/jsmith/.ssh/authorized_keys && chmod 600 /home/jsmith/.ssh/authorized_keys
```

Check it from your machine. It should print `root` without asking for a password:

```bash
# log in as jsmith and ask sudo who it runs as; prints root if it all works
ssh jsmith@pve1 sudo -n whoami
```

</details>

## Repo layout

| Path | Holds |
|------|-------|
| `niosx` | The one command you run |
| `config.env.example` | Settings template. Your copy, `config.env`, is gitignored |
| `scripts/` | The scripts `niosx` calls |
| `terraform/` | Starts services on registered hosts ([details](terraform/README.md)) |
| `tests/` | Stubbed test suite ([details](tests/README.md)) |
| `hub-app/` | Building hosts, demos and changes as a page, packaged for Holland Hub ([details](hub-app/README.md)) |

## More detail

<details>
<summary><b>Ready for a meeting?</b></summary>

```bash
# check every saved server the night before
./niosx ready
# check one again before the call
./niosx ready 205
```

OK means the check passed. FIX tells you what to do. LOOK means the
check could not confirm something, and blocks READY unless it says
"build only". Servers you switched off on purpose go in `LEFT_OFF` in
`config.env`, like `LEFT_OFF="205 206"`. They show as OFF and do not block
READY, unless you ask for one by its VMID. Services are checked as present,
not as answering.
Reading the Portal cannot confirm write access.

Exit codes are 0 for READY, 1 for NOT READY and 2 for bad arguments or
a missing config.env.

</details>

<details>
<summary><b>Copy a DNS zone</b></summary>

```bash
# list what the copy adds; it prints a check
./niosx zone plan --zone example.com --to-zone copy.example.com
# copy within 5 minutes, with that check and your ticket number
./niosx zone copy --zone example.com --to-zone copy.example.com --check <sum> --ticket CHG-1
# undo it: look first, then remove
./niosx zone clear --run <run-id> --dry-run
./niosx zone clear --run <run-id> --ticket CHG-1
```

Only primary cloud zones, up to 5,000 records, inside one account. Types
A, AAAA, CNAME, PTR, NS, DNAME, TXT, MX, SRV and CAA keep their data, TTL,
on/off state, comment and your own tags. The SOA, the zone's own name
servers and zone settings are not copied. A record already there is left
as it is, and one with different data is left alone and named. The
original zone stays on until you take a separate step.

After a finished copy, run `./niosx zone retire-plan --run <copy-id> --action disable`.
Within five minutes repeat with `retire` in place of `retire-plan`, add
`--check <sum> --word` and type the action exactly. Both zones must still
match for every record the tool can copy. Older runs without both zone IDs
cannot retire a zone. Use `./niosx zone clear --run <disable-id>` to turn
the original back on before clearing the copy.

**`clear` cannot undo a delete.** Restore the zone in the Portal instead, under
System > Recycle Bin, for up to 30 days. To remove the original, choose
`delete` in both commands and type `delete` after `--word`. The tool refuses
signed zones, child zones under the original and skipped or conflicting
records. It saves all original records privately beside the run record
in `<retire-id>.records`. The remaining copy is protected from clear.

Copy refuses when anything changed since the plan. Set `REQUIRE_TICKET=yes`
in `config.env` to refuse a copy, retirement, apply or clear without `--ticket`. Clear removes
only what that run added, newest first, and stops at anything it did not
make. It never removes a zone that was there before. A create that got no
clear answer stops clear until it shows up; only `--forget <mark>` drops it,
and only when you know it never landed.

</details>

<details>
<summary><b>Add many from a file</b></summary>

Put a file in `changes/` (git-ignored, so real names stay on your machine):

```csv
kind,where,name,type,value
record,example.com,app,A,192.0.2.20
record,example.com,@,MX,10 mail.example.com.
block,lab-space,branch,,198.51.100.128/25
reserve,lab-space,printer,,198.51.100.10
```

`record` adds a DNS record (A, AAAA, CNAME, PTR, TXT or MX) to a primary
cloud zone. `block` adds an address block to an IP space, `reserve`
reserves one address there (it must sit inside a subnet); their `name` is the block name or the
address comment. Up to 500 rows. It only adds, in file order.

```bash
# check every row; one bad row stops the plan and each is named
./niosx bulk plan --file new.csv
# add within 5 minutes, with that check
./niosx bulk apply --file new.csv --check <sum> --ticket CHG-1
# undo it
./niosx bulk clear --run <run-id> --dry-run
```

`--check`, `--ticket`, `REQUIRE_TICKET` and clear work as for zone copy.

</details>

<details>
<summary><b>Add one item and undo a run</b></summary>

Use the same fields as one row above. Pick one plan, then repeat its
fields with `apply` and the check printed by that plan within five minutes.

```bash
./niosx one plan --kind record --where example.com --name web --type A --value 192.0.2.20
./niosx one plan --kind reserve --where lab-space --name printer --value 198.51.100.10
./niosx one plan --kind block --where lab-space --name branch --value 198.51.100.128/25

./niosx one apply --kind record --where example.com --name web --type A --value 192.0.2.20 --check <sum> --ticket CHG-1
./niosx one status
./niosx runs --json
./niosx one clear --run <run-id> --dry-run
./niosx one clear --run <run-id> --ticket CHG-1
```

`runs` reads local run records only. Each line gives the job, run ID,
remaining count, time and description. A final line reports success or
failure. Use the listed job before `clear` and check the dry run first.
For a `retire` run use `zone clear`. Demos take no ticket.

</details>

<details>
<summary><b>Change one tag on address blocks</b></summary>

```bash
./niosx retag plan --space lab --tag Team --value west --under 192.0.2.0/24
./niosx retag apply --space lab --tag Team --value west --under 192.0.2.0/24 --check <sum> --ticket CHG-1
./niosx retag status
./niosx retag clear --run <run-id> --ticket CHG-1
```

Choose up to 500 blocks with `--under CIDR`, `--where-tag Site --where-value lab`
or both. Apply within five minutes. Blocks already right are skipped.
Other tags stay as they are, including `niosx_*` and `change_ref`. Clear
restores the old value or removes a newly added tag only where the same
block still has the value you set.

</details>

<details>
<summary><b>Move networks to another DHCP server or HA pair</b></summary>

```bash
./niosx move names
./niosx move plan --from old-server --to new-server --subnet 192.0.2.0/24
./niosx move apply --from old-server --to new-server --subnet 192.0.2.0/24 --check <sum> --ticket CHG-1
./niosx move status
./niosx move clear --run <run-id> --dry-run
./niosx move clear --run <run-id> --ticket CHG-1
```

`--from` and `--to` take a server or an HA pair. Leave out `--subnet` to
move everything, repeat it for several networks, or narrow the move with
`--space` or `--max N`. A network always takes all its DHCP ranges.

**Leases do not move.** A device keeps its address until it renews. Then it
may keep it, get another one, or get none. Move before leases start to run
out.

- Plan changes nothing and also names ranges that have no server at all.
- Each network moves before its ranges. If the Portal refuses a network, its
  ranges stay with it and the rest carries on.
- A network stays put if one of its ranges is on a third server. Plan names it.
- Every change is read back from the Portal, and all of them once more at the
  end.
- The Portal has no "change only if unchanged" for these. An edit made in the
  moment between Proxblox's last look and its write is overwritten.
- You cannot move to a NIOS server, to one half of an HA pair or into another
  IP space.
- Clear puts back only what that run moved, and only where it is still where
  the run put it. What was on the new server before stays there. If the answer
  to a change was lost, clear asks you to look in the Portal.

The last plan or apply is also saved as `~/.config/niosx/runs/move-report.csv`.

The planning and writing code is
[infoblox-ha-move](https://github.com/holland-built/infoblox-ha-move) (MIT).
It is in `scripts/move_ha_group.py`. Run on its own it only shows, for example
the ranges that have no server:
`python3 scripts/move_ha_group.py --fix-ranges --old <name>`.

</details>

<details>
<summary><b>Create a network</b></summary>

Use an existing IP space. The default is a subnet. Add `--kind block` for
an address block instead. Only an IPv4 subnet can take a DHCP range.
Repeat the planned fields within five minutes. Each check works once.

```bash
./niosx network plan --space lab --address 192.0.2.0/24 --name branch --range 192.0.2.10-192.0.2.40
./niosx network apply --space lab --address 192.0.2.0/24 --name branch --range 192.0.2.10-192.0.2.40 --check <sum> --ticket CHG-1
./niosx network status
./niosx network clear --run <run-id> --dry-run
./niosx network clear --run <run-id> --ticket CHG-1
```

Clear removes the range first. It leaves a network alone if it finds
something inside that the run didn't add.

</details>

<details>
<summary><b>Block or allow websites</b></summary>

A DNS policy must use the list for the action to take effect. Proxblox
only changes list entries. It leaves policies alone.

Give a short name such as `sites`. Proxblox adds your `OWNER-` prefix.
Use `block` or `allow` and up to 500 domains separated by spaces or commas.
Repeat the same name and action to add more domains. You need the original
local run record and the matching list in the same account.

```bash
./niosx lists plan --name sites --action block --domains example.com,shop.example.com
./niosx lists apply --name sites --action block --domains example.com,shop.example.com --check <sum> --ticket CHG-1
./niosx lists status
./niosx lists clear --run <run-id> --dry-run
./niosx lists clear --run <run-id> --ticket CHG-1
```

Use the check once within five minutes. Undo later additions first.
Clear removes only entries still marked for that run. The creating run
can remove the list only when there are no other entries or linked policies.

</details>

<details>
<summary><b>Compare a site</b></summary>

Use the IP space from a demo. Compare checks the address block, subnets,
tags, DNS zone and records against `scripts/demo-template.json`. It reads
the site without saving a plan or run. If the region is unclear, supply
`Americas`, `Europe` or `"Asia Pacific"`.

```bash
./niosx compare --space alex-branch
./niosx compare --space alex-branch --template Europe --json
```

</details>

<details>
<summary><b>Show the demo offline</b></summary>

```bash
# print the steps for one VM, or leave off the number for all
./niosx show 205
```

Follow the numbered steps on screen. The names come from
`terraform/niosx_hosts.json`. The walk shows what to expect and makes
no live checks. `show` picks a VM by the number at the end of its saved
name. For a custom name without one, leave off the number.

</details>

<details>
<summary><b>Join token vs API key</b></summary>

People mix these up. The scripts refuse a swapped secret, but it helps to know which is which.

| | Join token | CSP API key |
|---|---|---|
| Looks like | Long string ending in `.ibjt` | Long string, no `.ibjt` |
| Portal page | System > Administration > Join Tokens | Your name (top right) > API Keys |
| Used by | The appliance, once, to enrol itself | Terraform, on every run, acting as you |
| Goes in | `~/.config/niosx/jointoken` | `terraform/secrets.auto.tfvars` |

Name the join token after yourself. For about 2 minutes before the rename, the
host is called `ZTP_<token-name>_<digits>`.

Both files are gitignored. That stops accidents, but it does not stop
`git add -f`, screenshots or shell history. The join token is also written into
a seed ISO that stays on the Proxmox host. Only root there can read it, and the
token is taken off it once the host has joined.

</details>

<details>
<summary><b>Deploy options</b></summary>

```bash
# prompts for services
./niosx deploy
# no prompt
./niosx deploy --services dns,dhcp
# build the VM only
./niosx deploy --services none
# pick the VMID and name
./niosx deploy 210 edge-dns
```

The prompt lists the services your tenant offers, read live from
`/api/infra/v1/applications`:

```
Services available in this tenant:
   dfp,dns,dhcp,cdc,anycast,authn,ntp,discovery,dgw

Which should run on the new host?  (comma-separated, or 'none')
services [dns,dhcp]:
```

NIOS Grid Connector (`orpheus`) is left out, because the Portal allows it only
on NIOS appliances. MS AD Sync (`msad`) is retiring and is left out for new hosts. Give `discovery` and `dgw` a host of their own.

Registration takes about 2 to 3 minutes and services about 3 to 5 more. The
script waits up to 30 minutes.

| Arg / flag | Meaning | Default |
|------------|---------|---------|
| 1st arg | VMID | Next id from the counter |
| 2nd arg | VM name | `<owner>-<vmid>` |
| 3rd arg | Join token | The stored token file |
| `--services LIST` | Start these services and skip the prompt | Prompts |
| `--resume VMID` | Finish a half-built VM | |
| `--no-wait` | Return once the VM is running | Waits |

</details>

<details>
<summary><b>Build now, finish later (<code>--no-wait</code>)</b></summary>

Most of a deploy is waiting. `--no-wait` gives you your shell back in about 2
minutes, once the VM is running:

```bash
# run it as many times as you like
./niosx deploy --services dns --no-wait
```

Each run leaves a note in `~/.config/niosx/pending/<vmid>.json`. Later:

```bash
# what happened to them?
./niosx check
# start services on any that have registered
./niosx check --finish
# just that one
./niosx check 207 --finish
```

```
  207   <you>-207        vm:running  portal:<you>-207 10.0.0.9              services:dns,dhcp
        ready. Finish with: ./niosx check 207 --finish
```

Without `--finish`, `check` only reads. A node leaves the list once the Portal
shows it online with its services started, so after `--finish` run `check` once
more. If its VM is gone, `check` says so and stops retrying it.

Finish nodes one at a time. `--finish` runs Terraform against a local state
file, and two applies at once will fight. Building several with `--no-wait` at
the same time is fine.

</details>

<details>
<summary><b>Resume a half-built node</b></summary>

If a deploy dies after the VM exists, `./niosx list` shows it and flags a VM
with no join seed (it will never register on its own):

```
  250    jsmith-250    aa:bb:cc:dd:ee:ff   stopped   <- no join seed: ./niosx deploy --resume 250
```

```bash
# finish it
./niosx deploy --resume 250
# finish it and start services
./niosx deploy --resume 250 --services dns
```

Resume checks what the VM already has and runs only the missing steps: import
the disk, attach the join seed, start the VM, add services. If the VM already
booted without a seed, resume stops it, adds the seed and starts it again. An
appliance that boots without cloud-init never reads one later.

Resume only touches a VM that carries this tool's seed ISO or is named
`<OWNER>-<vmid>`. If only the name matches, it asks you to confirm, so run it
in a terminal. There is no `--yes`.

</details>

<details>
<summary><b>Which machine is which: the build ID</b></summary>

Each deploy writes a random build ID into the VM's notes (`Proxblox build
<id>`) and keeps it in `~/.config/niosx/builds/<vmid>.json`, with the VM's MAC
address and the Proxmox it is on. Resume, check and teardown compare all three
before every step that changes the VM. If another machine has taken the number
or the name, they stop. Keep that line in the notes.

VMs from before this have no ID. The commands still go by the seed and the
name for those. The Hub app only shows them.

</details>

<details>
<summary><b>Teardown</b></summary>

```bash
# show what would go, change nothing
./niosx teardown <vmid> --dry-run
# asks you to type the host name
./niosx teardown <vmid>
```

Teardown removes, in order: the host's services (through a Terraform plan it
checks touches only that host), the Portal host record, the Proxmox VM and
disk, and the seed ISO that holds your join token. The VMID is retired.

There is no `--all` and no `--yes`. For scripts, `--confirm "<host name>"`
needs the exact name. Add `--plan <code>` with the code from `--dry-run` to
stop if anything changed since then.

A host with a build ID is left alone if
the Portal shows services on it that this tool did not start, or does not answer.

> [!WARNING]
> Do not run `tofu destroy` to remove one host. It destroys the services of
> every host in your state. Do not run `qm destroy` first either, because that
> leaves an orphan record in the Portal.

</details>

<details>
<summary><b>Naming in a shared tenant</b></summary>

Many people share one Infoblox tenant, so `OWNER` from `config.env` prefixes
everything: the VM and Portal host are `<owner>-<vmid>`, and services are
`<owner>-<vmid>-dns`. Use your corporate login or initials.

| If | Then |
|----|------|
| `OWNER` is `CHANGEME`, empty, or generic (`lab`, `test`, `demo`, `poc`, `se`...) | Refused before anything is built |
| A name has characters outside `A-Z a-z 0-9 -` | Refused, because the name reaches a root shell on Proxmox |
| The host name already exists in the tenant | Refused, with the name that clashed |

Use your own API key, never a shared one, so every action traces back to a person.

</details>

<details>
<summary><b>Windows (WSL2)</b></summary>

Only WSL2 with Ubuntu works. Git Bash and PowerShell lack `rsync` and `python3`.

```powershell
# in PowerShell opened as admin: install WSL2 with Ubuntu, then reboot
wsl --install
```

```bash
# all of this runs inside Ubuntu
# install the tools the scripts use
sudo apt update && sudo apt install -y git rsync python3 curl openssh-client
# download OpenTofu's official installer
curl --proto '=https' --tlsv1.2 -fsSL https://get.opentofu.org/install-opentofu.sh -o install-opentofu.sh
# allow the installer to run
chmod +x install-opentofu.sh
# install OpenTofu as a normal Ubuntu package
sudo ./install-opentofu.sh --install-method deb
# delete the installer, it is no longer needed
rm -f install-opentofu.sh
# make an SSH key and print it; give it to your Proxmox admin (see Proxmox login)
ssh-keygen -t ed25519 && cat ~/.ssh/id_ed25519.pub
# stop git turning line endings into Windows ones, which breaks the scripts
git config --global core.autocrlf input
# download this repo into your Linux home folder
git clone https://github.com/holland-built/proxblox ~/proxblox && cd ~/proxblox
# check the tools work, without touching Proxmox or the Portal
./niosx test
```

- Clone into your Linux home (`~`), not `/mnt/c`. Copying the qcow2 from there is much slower.
- Your Windows downloads are at `/mnt/c/Users/<you>/Downloads/`. Use that path for `IMG`. Spaces in the file name are fine.
- Create the token file with `printf` inside WSL. Notepad adds a carriage return that breaks registration.
- Edit `config.env` with `nano` or `vi`. If it has Windows line endings, the scripts stop and tell you.

Status: the line-ending and space-in-filename cases have tests, but nobody has
run the whole path on a Windows machine yet. If you are first, please report
what broke.

</details>

<details>
<summary><b>Troubleshooting</b></summary>

| Symptom | Cause | Fix |
|---------|-------|-----|
| `Portal access forbidden (403)` | Missing permission | Ask your Portal admin for read access |
| `CSP rejected the API key (HTTP 401)` | Join token in `secrets.auto.tfvars`, or an old key | Get the API key from your name > API Keys |
| `does not look like a join token` | API key in the token file | The join token ends in `.ibjt` |
| `timed out waiting ... to register` | No DHCP lease, no outbound 443, or a CR in the token | Check the VM got an IP; `tr -d '\r'` the token file |
| Registered but never finishes | An SMBIOS serial is set | Never set one (see Reference) |
| `VMID already exists` | Id in use | Leave out the VMID |
| `genisoimage: command not found` | Missing on Proxmox | `ssh <you>@<pve> sudo apt install -y genisoimage` |
| `sudo: a password is required` | Your Proxmox login lacks passwordless sudo | Add the `/etc/sudoers.d/<you>` file (see Proxmox login) |
| `volume ... does not exist` after import | `POOL` is a `dir` storage | Use `zfspool` or `lvmthin` |
| `inconsistent result after apply` | Bare pool id | Use `infra/pool/<id>` |
| Deleted the VM, host still in Portal | Orphan record | Portal > Infrastructure > Hosts > Remove, or `DELETE /api/infra/v1/hosts/<id>` |
| `OWNER "lab" is too generic` | Shared tenant | Use your login or initials in `config.env` |
| `name ... contains characters that are not allowed` | Space, quote or `;` in a name | Letters, digits and hyphens only |
| `already exists in this shared tenant` | That host name is taken | Pick another `--name`, or tear the old one down |
| `PVE in config.env ends with a carriage return` | Saved by a Windows editor | `sed -i 's/\r$//' config.env` |
| Deploy died after the VM was created | Half-built node | `./niosx deploy --resume <vmid>` |

</details>

<details>
<summary><b>Reference: VMIDs, specs, console, static IP, env vars</b></summary>

### VMIDs are never reused

With no VMID given, the next id comes from a counter at `/etc/niosx/last_vmid`
on the Proxmox host (starts at 200). It only goes up, so deleting 203 does not
free 203. Ids in use are skipped. A VMID you pass yourself skips the counter.

### VM size

4096 MB RAM (balloon), 3 vCPU, 64 GB thin disk, 1 virtio NIC, q35, serial
console. This is Infoblox's smallest supported size (the 5 kQPS tier). Disk use
starts near 2.4 GB. Change `RAM`, `CORES` or `DISK` in `config.env`.

### Never set an SMBIOS serial

Infoblox uses serial numbers to provision hardware it sold. A VM with a made-up
serial waits to be claimed as hardware. It ignores the join token and never
contacts the Portal, and nothing logs an error.

| SMBIOS serial | Result |
|---------------|--------|
| None | Registered in about 100 seconds |
| Made-up value | No outbound 443, never registered |
| Removed, then rebooted | Contacted the Portal right away |

The script sets no serial. The console password comes from the serial, so there
is no console password. Manage the host through the Portal or API.

### Console

To read raw serial console output from the Proxmox host:

```bash
# press Enter on the VM's serial console and print what comes back for 3 seconds
{ printf "\n"; sleep 1; } | sudo socat -T3 - UNIX-CONNECT:/var/run/qemu-server/<vmid>.serial0
```

### Static IP

The script only does DHCP. To set a static IP by hand, add a cloud-init v2
`network-config` to the seed (`niosx_seed` in `scripts/lib.sh`, a third file
for `genisoimage`):

```yaml
version: 2
ethernets:
  nic0:
    match: { macaddress: "<vm-mac>" }
    addresses: [<ip>/<prefix>]
    gateway4: <gateway>
    nameservers: { addresses: [<dns1>, <dns2>] }
```

### Environment overrides

You normally leave these alone. The tests use them so they never read your real files.

| Variable | Points at |
|----------|-----------|
| `NIOSX_CONFIG` | `config.env` |
| `NIOSX_SECRETS` | `terraform/secrets.auto.tfvars` |
| `NIOSX_TOKEN_FILE` | `~/.config/niosx/jointoken` |
| `NIOSX_BUILDS_DIR` | `~/.config/niosx/builds` |
| `NIOSX_STATE_DIR` | `~/.config/niosx/teardown` |
| `NIOSX_PENDING_DIR` | `~/.config/niosx/pending` (the `--no-wait` notes) |
| `NIOSX_HOSTS_JSON` | `terraform/niosx_hosts.json`. Also sets `TF_VAR_hosts_file` so scripts and Terraform read the same file |

</details>
