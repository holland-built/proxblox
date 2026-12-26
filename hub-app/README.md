# Proxblox for Holland Hub

Prepare a customer demo in the Infoblox Portal, get a script for the call, change things live while the customer watches, and undo it all with one button. Proxblox never starts or stops a VM.

## First run

1. Open Proxblox. Enter your initials (2 to 20 letters, digits or hyphens, unique in the shared account) and the customer's name, and choose **See the plan**. Nothing is made until you choose **Build demo**.
2. For a real demo, save just your own **Infoblox Portal API key** in a plain text file named `.proxblox-key` in your home folder (on Windows, `%USERPROFILE%\.proxblox-key`), then open Holland Hub again. The Hub mounts the key read-only at `/run/secrets/portal-key`. You can open the page without a key.
3. The demo page is your script: what to show, what to look for and what you could say. **Ask it now** gets a live DNS answer. A new demo can take 2 minutes to reach the server. If it still does not answer, check your VPN.
4. After the call choose **Undo this demo**. It lists what goes, removes it, and looks in the Portal to check that the demo is gone.

| Menu | What it is for |
|---|---|
| Demos | Your open demo and its script. What you add during the call becomes a new step in it. |
| Make changes | Eight jobs, already filled in for your demo: a DNS name, a reserved IP, a subnet with DHCP, an address block, many at once, a domain list, a zone copy, and a tag on many blocks. |
| Undo | Everything you made that is still there, by demo. |

- **Save a domain list** only saves the list. A security policy must use it for it to take effect, and Proxblox never changes a policy.
- **Change a tag on many blocks** also changes blocks Proxblox did not make. Undo puts the old values back, except where somebody changed them since.
- After a zone copy, **Old zone** disables or deletes the original. You type the word to confirm. **A deleted zone cannot be brought back.** A copy stays when its old zone is off or deleted.
- If something was made but the Portal never confirmed it, try Undo again later. Use **It was never made** only after checking the Portal. It drops the entry from the list and cannot remove something that appears later.

## Practice without an account

With `HUB_DEMO=1`, all data is made up. The app uses a local Portal and answers DNS inside the container. Choose a server marked online with DNS. Try copying `example.com` to `copy.example.com`, or pick this file under **Add many at once**. You can also paste plain lines there, such as `desk 192.0.2.10`.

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
| `end` | Only for `/api/clear`: the demo's `run`. Undoes the demo and every job that belongs to it. |
| `retire` | Use a completed zone copy's `run` and choose `action` of `disable` or `delete`. At start, add `word` matching the action exactly in lowercase. |
| `retag` | Give the IP `space`, target `tag` and new `value`. Select address blocks by `under` (CIDR), by `where_tag` and `where_value` together, or by both filters. Tags starting with `niosx_` and the `change_ref` tag are protected. |

In practice, copy `practice.lab.example.com` to `copy.example.com` first. Retiring affects the original zone. **Delete removes its records and cannot be undone.** To undo a disable or tag change, preview `/api/clear` with the job and its new run ID, then repeat with `dry_run` set to `false` and the preview's `confirm`.

## Connections and storage

Live mode calls `csp.infoblox.com` over HTTPS on port 443. Asking for a DNS answer sends one UDP query to the selected server's Portal IP on port 53. That address varies by account. Practice needs no network access.

The Hub supplies sign-in. **Never publish the app port on anything other than 127.0.0.1.** The app uses HTTP port 8080 inside the container. Give user 10001 a writable volume at `/data` and a temporary `/tmp`. Everything else can be read-only.

Keep the data volume when replacing or removing the app. It holds the owner, the last unused upload, plans, run records and version. Losing those records can leave a demo you cannot undo from the page. Practice keeps its own files under `/data/practice`. The Hub handles updates and asks separately before erasing data. The oldest supported format is 1.0.0.

## Build and check on a Mac

From the repository root, run `./niosx test` for the stubbed suite and `hub-app/build.sh` for both Linux images. Docker with buildx and support for arm64 and amd64 is required. The image archives and their checksums go in `hub-app/dist/`.

Run `hub-app/tests/smoke.sh` after committing. It builds from the commit, uses 127.0.0.1 port 18080, runs offline practice with a disposable Docker volume and checks recovery after a stop. Use Gitleaks on the build Mac for the automated scan. `node hub-app/tests/page.mjs` walks through a whole call and its faults in two browsers at four sizes. Check made-up names separately before handover. Hub installation depends on the Hub's own installer.
