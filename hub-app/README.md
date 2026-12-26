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
- After a zone copy, **Old zone** disables or deletes the original. You type the word to confirm. **Undo** turns a disabled zone on again. A deleted zone is restored in the Portal instead ([how](#get-a-deleted-zone-back)). A copy stays when its old zone is off or deleted.
- If something was made but the Portal never confirmed it, try Undo again later. Use **It was never made** only after checking the Portal. It drops the entry from the list and cannot remove something that appears later.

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

In practice, copy `practice.lab.example.com` to `copy.example.com` first. Retiring affects the original zone. **Delete removes its records, and Undo cannot bring them back.** With a real account the Portal's recycle bin can. To undo a disable or tag change, preview `/api/clear` with the job and its new run ID, then repeat with `dry_run` set to `false` and the preview's `confirm`.

## Connections and storage

Live mode calls `csp.infoblox.com` over HTTPS on port 443. Asking for a DNS answer sends one UDP query to the selected server's Portal IP on port 53. That address varies by account. Practice needs no network access.

The Hub supplies sign-in. **Never publish the app port on anything other than 127.0.0.1.** The app uses HTTP port 8080 inside the container. Give user 10001 a writable volume at `/data` and a temporary `/tmp`. Everything else can be read-only.

Keep the data volume when replacing or removing the app. It holds the owner, the last unused upload, plans, run records and version. Losing those records can leave a demo you cannot undo from the page. Practice keeps its own files under `/data/practice`. The Hub handles updates and asks separately before erasing data. The oldest supported format is 1.0.0.

## Build and check on a Mac

From the repository root, run `./niosx test` for the stubbed suite and `hub-app/build.sh` for both Linux images. Docker with buildx and support for arm64 and amd64 is required. The image archives and their checksums go in `hub-app/dist/`.

Run `hub-app/tests/smoke.sh` after committing. It builds from the commit, uses 127.0.0.1 port 18080, runs offline practice with a disposable Docker volume and checks recovery after a stop. Use Gitleaks on the build Mac for the automated scan. `node hub-app/tests/page.mjs` walks through a whole call and its faults in two browsers at four sizes. Check made-up names separately before handover. Hub installation depends on the Hub's own installer.
