# Proxblox for Holland Hub

Sales engineers can build a demo in the Infoblox Portal, walk through it on a call and clear what they made. You can also copy a DNS zone inside one account, add rows from a CSV and list your NIOS-X servers. Proxblox never starts or stops a VM.

## First run

1. Open Proxblox and enter your login or initials. Pick something unique in the shared account, 2 to 20 letters, digits or hyphens.
2. For a real demo, save just your own **Infoblox Portal API key** in a plain text file named `.proxblox-key` in your home folder (on Windows, `%USERPROFILE%\.proxblox-key`), then open Holland Hub again. The Hub mounts the key read-only at `/run/secrets/portal-key`. You can open the page without a key.
3. Choose a demo name and region. A server is optional. Choose **See the plan**, check the list and build. Use **Ask it now** to test DNS separately. A new demo can take 2 minutes to reach the server. If it still does not answer, check your VPN.
4. Preview Clear before confirming. If a create got no reply, try Clear again later. Use **It was never made** only after checking the Portal. That choice drops an entry from the local record and cannot remove an object that appears later.

Choose **Add one** to add a DNS record, reserve an IP inside a subnet or add an address block. Check the plan before choosing **Add**. To remove what a job added, choose **Undo**, review the items and confirm.

| Job | What to enter |
|---|---|
| Create a network | Choose a subnet or address block. Give the IP space, address with size and name. An IPv4 subnet can include a DHCP range. |
| Block websites | Choose Block or Allow, name your list and paste domains. Proxblox adds your owner prefix. Reuse the same name and purpose to add more sites to a list you created here. |
| Compare a site | Enter the IP space and optionally choose a regional template. This only reads the site. |

**Block websites** changes only the custom list. A security policy must use the list for it to take effect. Undo later additions before undoing the job that created the list.

## Practice without an account

With `HUB_DEMO=1`, all data is made up. The app uses a local Portal and answers DNS inside the container. Choose a server marked online with DNS. Try copying `example.com` to `copy.example.com` in the default view, or upload this CSV.

```csv
kind,where,name,type,value
record,example.com,desk,A,192.0.2.10
block,practice,west,,198.51.100.0/24
reserve,practice,printer,,192.0.2.18
```

You can add up to 500 rows in a file of up to 512 KB. Uploading the same file name replaces the local copy.

Try creating subnet `203.0.113.0/24` in the `practice` IP space. Compare `practice` with the Americas template to see the extra subnet. Try adding `www.example.com` to a block list named `web`. Both jobs appear in **Undo**.

## Hub server jobs

Send the same fields to `/api/plan` and `/api/start`. Include any ticket in both requests. Add the single-use `confirm` from the plan to the start request within five minutes.

| Job | Fields |
|---|---|
| `retire` | Use a completed zone copy's `run` and choose `action` of `disable` or `delete`. At start, add `word` matching the action exactly in lowercase. |
| `retag` | Give the IP `space`, target `tag` and new `value`. Select address blocks by `under` (CIDR), by `where_tag` and `where_value` together, or by both filters. Tags starting with `niosx_` and the `change_ref` tag are protected. |

In practice, copy `practice.lab.example.com` to `copy.example.com` first. Retiring affects the original zone. **Delete removes its records and cannot be undone.** To undo a disable or tag change, preview `/api/clear` with the job and its new run ID, then repeat with `dry_run` set to `false` and the preview's `confirm`.

## Connections and storage

Live mode calls `csp.infoblox.com` over HTTPS on port 443. Asking for a DNS answer sends one UDP query to the selected server's Portal IP on port 53. That address varies by account. Practice needs no network access.

The Hub supplies sign-in. **Never publish the app port on anything other than 127.0.0.1.** The app uses HTTP port 8080 inside the container. Give user 10001 a writable volume at `/data` and a temporary `/tmp`. Everything else can be read-only.

Keep the data volume when replacing or removing the app. It holds the owner, uploaded files, plans, run records and version. Losing those records can leave a demo you cannot clear from the page. Practice keeps its own files under `/data/practice`. The Hub handles updates and asks separately before erasing data. The oldest supported format is 1.0.0.

## Build and check on a Mac

From the repository root, run `./niosx test` for the stubbed suite and `hub-app/build.sh` for both Linux images. Docker with buildx and support for arm64 and amd64 is required. The image archives and their checksums go in `hub-app/dist/`.

Run `hub-app/tests/smoke.sh` after committing. It builds from the commit, uses 127.0.0.1 port 18080, runs offline practice with a disposable Docker volume and checks recovery after a stop. Use Gitleaks on the build Mac for the automated scan. Check the missing-key message, made-up names and browser behaviour separately before handover. Hub installation depends on the Hub's own installer.
