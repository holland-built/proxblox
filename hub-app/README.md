# Proxblox for Holland Hub

Build a NIOS-X host on your Proxmox and join it to the Infoblox Portal. Prepare a customer demo, get a script for the call, change things live while the customer watches, and undo it all with one button.

## First run

1. Open Proxblox and enter your initials (2 to 20 letters, digits or hyphens, unique in the shared account). To build hosts, [set up Proxmox](#build-a-host) once. For a demo on a new host, choose **Customer demo** on **Hosts**. For a demo without a new host, open **Demos**, choose **New demo** if you already have one, enter the customer's name and choose **See the plan**. On that page, nothing is made until you choose **Build demo**.
2. For a real demo, save just your own **Infoblox Portal API key** in a plain text file named `.proxblox-key` in your home folder (on Windows, `%USERPROFILE%\.proxblox-key`), then open Holland Hub again. The Hub mounts the key read-only at `/run/secrets/portal-key`. You can open the page without a key.
3. The demo page is your script: what to show, what to look for and what you could say. **Ask it now** gets a live DNS answer. A new demo can take 2 minutes to reach the server. If it still does not answer, check your VPN.
4. After the call choose **Undo this demo**. It lists what goes, removes it, and looks in the Portal to check that the demo is gone.

| Menu | What it is for |
|---|---|
| Hosts | Build a host, watch it being built, turn it on or remove it. **Used by** shows the office or demo on each host. From here you also open [Clear old hosts](#clear-old-hosts). |
| Demos | Make a [branch office](#new-branch-office) or a customer demo. Open **All my demos** to check or undo either kind. Each office has its own Undo. |
| Changes | Nine jobs in groups: DHCP ([Move DHCP](#move-dhcp)), DNS (add a name, copy a zone), addresses (add a network, reserve an IP, add an address block, change a tag on many blocks), and more (add many at once, save a domain list). |
| Undo | Everything you made that is still there, by demo. |

- A change belongs to a demo only when you start it with the demo's own buttons under **If they ask**, or choose the demo under **For**. It is then filled in for that demo and undone with it.
- **Save a domain list** only saves the list. A security policy must use it for it to take effect, and Proxblox never changes a policy.
- **Change a tag on many blocks** also changes blocks Proxblox did not make. Undo puts the old values back, except where somebody changed them since.
- After a zone copy, **Old zone** disables or deletes the original. You type the word to confirm. **Undo** turns a disabled zone on again. A deleted zone is restored in the Portal instead ([how](#get-a-deleted-zone-back)). A copy stays when its old zone is off or deleted.
- If something was made but the Portal never confirmed it, try Undo again later. Use **It was never made** only after checking the Portal. It drops the entry from the list and cannot remove something that appears later.

## Build a host

The page runs the same scripts as `./niosx deploy`, `check`, `list` and `teardown`. It needs three things once.

1. **An SSH key for Proxmox, without a passphrase.** Make one with `ssh-keygen -t ed25519 -N "" -f ~/.proxblox-proxmox-key`. Add the line in `~/.proxblox-proxmox-key.pub` to `~/.ssh/authorized_keys` of the login on Proxmox. Put `from="<your computer's address>" ` in front of that line to accept the key from your computer only.
2. **A join token.** In the Portal, open **System > Administration > Join Tokens**, make one, and save just the token in a file named `.proxblox-join-token` in your home folder. It ends in `.ibjt`.
3. **The server image on Proxmox.** Download the NIOS-X On-Prem QCOW2 from the Portal and copy it to `/var/lib/vz/template/qcow` on Proxmox. The newest `NIOS-X*.qcow2` there is used.

Then open Holland Hub again, choose **Set up Proxmox**, and fill in the address, login, storage and network bridge. **Save and check** only looks. It changes nothing on Proxmox. The first time it shows the fingerprint of the machine that answers. Compare it with your Proxmox: open the server there, choose **Shell** and type `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`.

> The login must be root, or be able to run any command with `sudo` without a password. The scripts use `qm` and write to `/etc/pve`, so an API token or a Proxmox role is not enough. Treat this key like the root password.

On **Hosts**, pick one option under **What is it for?**

| Choice | What to do |
|---|---|
| Just a host | Check the name and tick the services. **More services** shows the rest. Choose **Build host**. |
| Branch office | Name the office and check the network picked for you. **Build host and office** makes a DNS and DHCP host and sets up the office. To pick another host or DNS zone, choose **Change host or zone**. |
| Customer demo | Give the customer or call a name and pick the region. **Build host and demo** checks the name first, builds a DNS and DHCP host, then adds the site and sample names. **Open it** takes you to the script. **Use a host you have** takes your answers to New demo. |

If the demo stops part way, the host stays. If you see **Undo**, use it to remove what the demo made, then go back to **Hosts** and choose **Try again**. **Change the demo** lets you correct the name. Undoing a demo after a call also leaves the host.

| Good to know | |
|---|---|
| Time | 10 to 15 minutes, most of it while the new server updates itself. You can close the page or restart the Hub. The build goes on where it was. |
| Name | Starts with your initials, then letters and digits. The suggested number is never used twice. For a demo, use your initials, a hyphen and digits only, such as jsmith-257. |
| Size | The minimum is 3 processors, 4 GB memory and 64 GB disk. Discovery Gateway starts with 4 processors. Network Discovery starts with 8 processors, 16 GB memory and 100 GB disk. Choose **Change** to set your own size. |
| Services | DNS, DHCP and NTP are in view. **More services** lists Anycast, Data Connector, DNS Forwarding Proxy, Access Authentication, Discovery Gateway and Network Discovery when your account offers them. The last two each need a host of their own. MS AD Sync only shows on hosts that already run it. NIOS Grid Connector is not there, because the Portal allows it only on NIOS appliances. |
| Ready | Only once the Portal shows the host online and every service you picked as started on it, and the join token is off its start disk. |
| Remove | Shows what goes first. It removes the machine, its host in the Portal and its services, and cannot be undone. It stops if anything changed since you looked, or if the host runs a service that was started elsewhere. |
| Built with `./niosx` | You can see it here, marked **Built outside Proxblox**. Turn it on or remove it where you built it. |
| Safety | Every machine gets a random build ID in its notes on Proxmox. Proxblox compares that ID, the network address of the machine and the Proxmox it is on before every step, and leaves any other machine alone. Keep the notes as they are. It never sets a serial number. |
| Join token | It is on a small start disk that only root on Proxmox can read, and is taken off once the host has joined. If that fails, the page says the host is built with one step left, and **Try again** does it. |
| New Proxmox | If you installed Proxmox again, open **Proxmox was installed again** in the settings and enter its new fingerprint. Until then Proxblox refuses it. Hosts from before the new installation can no longer be changed here. |

The first seven have been started together on one real host with 4 GB of memory. Discovery Gateway and Network Discovery use the same call and have not been started on a real host yet. Which ones start also depends on your licences.

## New branch office

Makes a host with its own network, DHCP and DNS in one go. Open **Demos** and choose **New branch office**. If a script opens, choose **All my demos** first.

1. Type the office name. The DNS zone fills itself in, and a free-looking network is picked for you. Change either if you like.
2. Leave **Build a new one**, or pick one of your hosts that is on and runs DNS and DHCP.
3. **What you get** shows everything that will be made. **Build branch office** makes it. You can close the page.

| Good to know | |
|---|---|
| Network | From /16 to /27. Of a /24, DHCP hands out .100 to .199. |
| DNS | The zone gets three names: `router`, `printer` and `files`. |
| IP space | A new host gets a space of its own, named after you and the office. A host that already has one keeps it. |
| While it is made | Follow it on **Hosts**. Find it under **Demos** in **Your offices**. Choose **Check** for the script and **Copy the results** for the readiness report. |
| If it stops | The host is not built twice. The page says what was made and what to do. |
| Undo | Under **Your offices**, or on **Undo**. Removes the network, DHCP and DNS. The host stays until you remove it. |

## Clear old hosts

Lists your hosts that have been off for 7 days or more and are used by no network, DHCP range, DHCP pair, DNS zone, name server group or open demo. Open it with the link next to **Your hosts**.

- Nothing is ticked for you. Tick up to five, read what goes, then choose **Remove**. It cannot be undone.
- Every host is checked again just before it goes. One that is on again or in use by then is left alone.
- **Keep it** takes a host off this list. It is still in **Your hosts**.
- **Off, but still used** says what still uses a host. Take it out there in the Portal first.
- If the Portal does not answer in full, no host is called unused.

## Move DHCP

Moves networks and their DHCP ranges from one DHCP server or HA pair to another. Open **Changes**, or choose **Move DHCP here** next to one of your hosts. That link shows once the host is on, runs DHCP and is in the Portal.

1. Pick **From** and **To**. Names that start with your initials come first, and the plan warns you about any other. Fill in **Only these networks** to move a few, or leave it empty for all.
2. **See the plan** lists what will move, what stays and why. It changes nothing.
3. **Move N networks** does it, then reads every item back from the Portal.

| Good to know | |
|---|---|
| Leases | They do not move. A device keeps its address until it renews. Then it may keep it, get another one or get none. Move before leases start to run out. |
| What stays | A network with a DHCP range on a third server stays where it is, with all its ranges. The rest moves, and the page then says **Not everything was moved**. |
| A range with no server | It hands out no addresses before the move, and none after it. |
| Not in **To** | NIOS servers, and a server that is part of an HA pair. Pick the pair. |
| Undo | Puts back only what that move changed, and only where nobody changed it since. If the Portal's answer to a change got lost, Undo tells you which one to look at, and still puts back the rest. |
| During a demo | A move stays apart from your demos. Choose a demo under **For** to have it undone with that demo. |

Tried from this page on a real account with two made-up networks and their ranges, moved and put back. Not tried with devices that were using their addresses.

## Get a deleted zone back

1. Sign in to the Infoblox Portal and open **System > Recycle Bin**.
2. Find the zone by its name, select it and choose **Restore**, then **Confirm**.
3. Look at the zone's names before you rely on it.

The Portal keeps deleted items for up to 30 days. Anybody with the right access can empty the bin sooner, so it is not a backup.

After a restore, **Undo this demo** still removes both zones. For a copy made outside a demo, Proxblox keeps the copy even though the old zone is back. Remove that copy in the Portal if you no longer want it.

## A real call, start to finish

This was done on the real Portal with version 1.3.0 on December 26, 2026, with a made-up customer. In the pictures the engineer's initials and the account name are replaced.

| Step | What happened |
|---|---|
| Build the demo | 8 things made in about 12 seconds |
| Add the name `loans` | Became step 6 of the script |
| **Ask it now** | The lab server gave the right address for `loans` |
| Copy the zone | 6 names copied |
| Delete the old zone | In the Portal's recycle bin seconds later |
| Restore it | Back in 3 seconds, with all 6 names |
| **Undo this demo** | 16 things removed, nothing left |

The pictures below are from version 1.3, so the tabs at the top look different now.

The lab server answers for the name added during the call:

![The demo script. Step 6 shows the lab server's answer for the new name.](guide/live-answer.png)

Deleting the old zone asks you to type the word. This picture is from version 1.3.1 with practice data, because the text changed after this test:

![The delete question. It says the zone can be restored in the Portal for up to 30 days.](guide/delete-old-zone.png)

After the restore, the demo was ready to show again and the lab server answered as before:

![The demo page says Ready to show.](guide/after-restore.png)

One button cleaned up everything, the restored zone included:

![Nothing of yours is left for acme-bank. Undid 16 things.](guide/nothing-left.png)

The restore was sent through the Portal's API, not clicked in the Portal. It was tried with one small zone whose names were all added by hand. Names that devices register by themselves were not tried.

If **Ask it now** gets no answer from a server that is running, another Docker network on your laptop may be using the same addresses as your lab. That happened during this test, and it worked again once that network was gone.

## Practice without an account

With `HUB_DEMO=1`, all data is made up. The app uses a local Portal and a pretend Proxmox, and answers DNS inside the container. A host is ready in under a minute. Choose a server marked online with DNS. To try **Move DHCP**, move from `old-pair`: one of its networks has to stay unless you move to `branch-dhcp`. Try copying `example.com` to `copy.example.com`, or pick this file under **Add many at once**. You can also paste plain lines there, such as `desk 192.0.2.10`.

```csv
kind,where,name,type,value
record,example.com,desk,A,192.0.2.10
block,practice,west,,198.51.100.0/24
reserve,practice,printer,,192.0.2.18
```

You can add up to 500 rows in a file of up to 512 KB. The app keeps one upload at a time and removes it once it is used.

## Hub server jobs

Send the same fields to `/api/plan` and `/api/start`. Include any ticket in both requests. Add `call` with a demo's run ID to link a job to that demo. Add the single-use `confirm` from the plan to the start request within five minutes.

| Job | Fields |
|---|---|
| `end` | Only for `/api/clear`: the demo's `run`. Undoes the customer demo and its linked changes. Offices stay until you undo them separately. |
| `retire` | Use a completed zone copy's `run` and choose `action` of `disable` or `delete`. At start, add `word` matching the action exactly in lowercase. |
| `retag` | Give the IP `space`, target `tag` and new `value`. Select address blocks by `under` (CIDR), by `where_tag` and `where_value` together, or by both filters. Tags starting with `niosx_` and the `change_ref` tag are protected. |

In practice, copy `practice.lab.example.com` to `copy.example.com` first. Retiring affects the original zone. **Delete removes its records, and Undo cannot bring them back.** With a real account the Portal's recycle bin can. To undo a disable or tag change, preview `/api/clear` with the job and its new run ID, then repeat with `dry_run` set to `false` and the preview's `confirm`.

## Connections and storage

Live mode calls `csp.infoblox.com` over HTTPS on port 443, and your Proxmox over SSH on port 22 when it is set up. Asking for a DNS answer sends one UDP query to the selected server's Portal IP on port 53. That address varies by account. Practice needs no network access.

The Hub supplies sign-in. **Never publish the app port on anything other than 127.0.0.1.** The app uses HTTP port 8080 inside the container. Give user 10001 a writable volume at `/data` and a temporary `/tmp`. Everything else can be read-only.

Keep the data volume when replacing or removing the app. It holds the owner, the last unused upload, plans, run records and version. It also holds your Proxmox settings and which services run on which host. Losing those records can leave a demo or a host you cannot undo or remove from the page. The keys are never stored there: they are read from `/run/secrets/portal-key`, `/run/secrets/proxmox-key` and `/run/secrets/join-token`, and copied to a private folder in memory while the app runs. Practice keeps its own files under `/data/practice`. The Hub handles updates and asks separately before erasing data. The oldest supported format is 1.0.0.

## Build and check on a Mac

From the repository root, run `./niosx test` for the stubbed suite and `hub-app/build.sh` for both Linux images. Docker with buildx and support for arm64 and amd64 is required. The image archives and their checksums go in `hub-app/dist/`.

Run `hub-app/tests/smoke.sh` after committing. It builds from the commit, uses 127.0.0.1 port 18080, runs offline practice with a disposable Docker volume and checks recovery after a stop. Use Gitleaks on the build Mac for the automated scan. `node hub-app/tests/page.mjs` walks through a whole call, a whole host and their faults in two browsers at four sizes. Check made-up names separately before handover. Hub installation depends on the Hub's own installer.
