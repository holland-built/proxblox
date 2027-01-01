# 1.11.0

- Show DHCP moving between two of your hosts from a customer demo. Open the demo and choose Move DHCP under If they ask.
- See which host runs the practice network before and after, then move it back.
- It only moves the practice network that demo made. Undo removes it and keeps both hosts. No device is tested.

# 1.10.0

- Branch offices are now under Demos, and the Offices tab is gone. Make one with **New branch office**, then check, open or undo it from the same list.
- Hosts links straight to the office or demo that uses each host.
- Undoing a demo never touches an office, and the other way round.
- Offices you already have, and saved links to them, still work.

# 1.9.0

- Imports and zone copies are faster, and so is checking a file before you add it. On a real account, checking 30 records went from 6.5 seconds to 0.9, and adding them from 20 to 12.
- When the Portal is busy, Proxblox waits and tries its reads again, and says so. It never sends the same change twice.

# 1.8.0

- Open an office or a demo before a call and it checks itself: the host, its services, DHCP and a live DNS answer. It says Ready, or what to do next.
- The results sit above the script. You can copy them or check again.
- Each host has its own Check.
- A demo without a host is no longer called ready.

# 1.7.0

- Choose **Just a host**, **Branch office** or **Customer demo** on Hosts. Your answers stay when you switch.
- A demo can build its own host. Proxblox checks the name before building and picks up where it stopped after a restart. Undo removes the demo and leaves the host.
- Discovery Gateway and Network Discovery start with larger sizes. You can change them.
- MS AD Sync still shows on existing hosts. It is no longer offered on the build form.

# 1.6.0

- Offices has its own tab: make a branch office there, and see and undo the ones you have.
- Your hosts show which office or demo uses each one.
- Make changes is now Changes, with its nine jobs in groups. "Add a subnet with DHCP" is now "Add a network".
- A change belongs to a demo only when you start it from that demo, or choose the demo under For. Before, it went to your newest demo by itself, and undoing that demo also undid the change.
- Undo now says that hosts are not in its list, and links to them.
- Pages wait a moment for an office that is being finished, instead of saying that a job is running.

# 1.5.0

- New branch office: one press makes a host with its own network, DHCP range and DNS zone, on a new host or on one you have. Undo removes the network, DHCP and DNS again.
- Clear old hosts: see which of your hosts have been off for a week and are used by nothing, tick the ones to remove, or keep them out of the list. Hosts that are off but still used are shown with what uses them.
- When Undo cannot find something it asked the Portal for, you can now say it was never made, and undo the rest.
- After you remove a host, Build it again fills in the form with the same name and services.

# 1.4.0

- Build a host is the first page: pick a name and services, and Proxblox makes the server on your Proxmox and joins it to the Portal.
- Pick from 10 services. Discovery Gateway and Network Discovery each get a host of their own. NIOS Grid Connector is not in the list, because the Portal allows it only on NIOS appliances.
- Move DHCP: move networks and their ranges to another DHCP server or HA pair, from Make changes or from one of your hosts. See first what moves and what stays, and undo exactly that move.
- Builds go on when you close the page or restart the Hub. You see five steps with their times, and what to do when one stops.
- See your hosts, turn one on, put a demo on it, or remove it after checking what goes.
- Every host gets a random build ID. Proxblox starts, checks and removes only the exact machine it built, and stops when anything changed since you looked.
- You confirm the fingerprint of your Proxmox once. A changed one is refused until you enter the new fingerprint.
- New settings: your Proxmox address, login, storage and bridge. Two new key files: an SSH key for Proxmox and a join token. Demos work without them.

# 1.3.1

- A deleted zone can be restored from the Portal's recycle bin for up to 30 days. The app now says so, and says where.

# 1.3.0

- A simpler page: Demos, Make changes and Undo.
- One button undoes a demo and everything you added during the call, then checks that it is gone.
- What you add during a call becomes a new step in your script, with a line to say.
- Forms arrive filled in for your demo. Paste many names at once, without a file.
- Change one tag on many address blocks, and put the old values back.
- After copying a zone, disable or delete the old one by typing the word.
- Mistakes are shown beside the field, in plain words.

# 1.2.2

- Copying a zone right after building a demo is no longer refused with "Something changed since the plan".

# 1.2.1

- The Proxblox name stays on one line, and the menu gets its own row on laptop screens.
- The missing-key message says where to save your Portal key.

# 1.2.0

- Create a subnet or address block and undo it.
- Create or extend your own block and allow lists, then undo just your additions.
- Compare a site with its template without changing it.

# 1.1.0

- Add one DNS record, reserve an IP or add an address block without a CSV.
- Undo a job after checking what it would remove.

# 1.0.0

- Build a demo, check each item and ask a server for a DNS answer.
- Preview zone copies, CSV additions and clears before confirming.
- Practise offline with made-up data stored separately.
