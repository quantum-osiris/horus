# Moving quantum-osiris to devinphillipdavis on GitHub

Checked December 27, 2026, from full clones of every repo on both accounts. Nothing has been moved, renamed, pushed or deleted.

## Where things stand

- quantum-osiris has 28 repos: 22 public and 6 private.
- devinphillipdavis has 13 public repos. I can't see whether it also has private ones.
- 10 names exist on both accounts. For those, every line of code on devinphillipdavis is already in the quantum-osiris copy.
- The other 18 names are free on the new account, as far as its public repos show.

## The 10 names on both accounts

"Newer" counts commits on the main branch that only quantum-osiris has. "Unique" counts branch and tag commits that only devinphillipdavis has. Tags with the same name point to the same commit on both sides.

| Repo | Newer on quantum-osiris | Unique on devinphillipdavis | Pull requests, old / new account | How to move it |
|---|---|---|---|---|
| osiris-cli | 698 | 0 | 166 / 7 | Rename the new account's copy, then transfer |
| dnalang-core | 52 | 0 | 22 / 11 | Rename the new account's copy, then transfer |
| osiris-android | 23 | 1 merge commit, same files as a commit quantum-osiris has | 12 / 6 | Merge into the new account's copy |
| osiris-governance | 22 | 0 | 3 / 6 | Update the new account's copy |
| bridge | 9 | 0 | 1 / 6 | Update the new account's copy |
| organism_sim | 4 | 0 | 1 / 2 | Update the new account's copy |
| dna-evolver | 2 | 0 | 0 / 0 | Update the new account's copy (its main branch is called master) |
| osiris-mobile-termux | 1 | 0 | 0 / 3 | Update the new account's copy |
| osiris-cybercontext | 1 | 0 | 0 / 17 | Update the new account's copy |
| osiris | 1 | 0 | 0 / 0 | Un-archive, then update the new account's copy |

What the code comparison can't carry: pull request discussions. Updating a copy keeps the new account's pull requests, and the old account's stay in the old repo. A transfer brings them along. That is why osiris-cli and dnalang-core are transferred.

osiris-android on quantum-osiris is a fork of the devinphillipdavis one, so GitHub won't transfer it there. "Leave fork network" would allow it, but it permanently deletes that repo's pull requests. Merging avoids that.

## What depends on the old address

| What | What happens after the move | Fix |
|---|---|---|
| quantumagentlab.com (and mcp.quantumosiris.com) | Vercel builds it from quantum-ide's main branch. The live version should stay up, but new merges won't deploy until Vercel is reconnected. | Install Vercel's GitHub app on the new account and reconnect the project |
| quantumosiris.com | Its live version was built from quantum-osiris-portfolio and uploaded by hand. | Same reconnect if you want automatic deploys |
| Second Vercel team, osiris-ef51 | It also builds quantum-ide. I can't see into that team. | Reconnect it or retire it |
| Vercel projects v0-ui (from osiris-cli), horus and horus-5vdg | v0-ui stops updating. The latest horus and horus-5vdg builds had already failed. | Reconnect or retire |
| Supabase preview checks on quantum-ide | They stop until Supabase's GitHub app is on the new account. | Reinstall it |
| Claude's GitHub access | It covers quantum-osiris only. I can't write to devinphillipdavis. | Install the Claude app on the new account and connect that account |
| GitHub sign-in on Quantum Agent Lab | It uses an app registered under a GitHub account's developer settings. It doesn't move with a repo, and I can't see which account owns it. | Check, and transfer the app before closing any account |
| HORUS app update check | `MainRevision.kt` refuses redirects, so the installed app will say it couldn't check GitHub. | Release a fixed app before moving horus |
| `horus android update` in Termux, the installer and APK download | They should follow GitHub's redirect. The raw-file and source-download addresses did for another moved repo. | Update the addresses in the same release |
| osiris-cli's pinned packages | dnalang-core, organism_sim, bridge and osiris-governance are pinned to quantum-osiris addresses. osiris-android's checks also pin osiris-governance. | They work while the old repos or redirects exist. Repoint before closing the old account |
| Test workflows in bridge and organism_sim | They fetch sister repos from quantum-osiris. | Repoint |
| Quantum Agent Lab's repo import list and links | Three repos are listed by their old address, and links go to the old profile. | Repoint |
| Citation files and badges | bridge, organism_sim, osiris-cli and osiris-qec name the old address. | Repoint |
| Zenodo records | DOIs don't change. The records' GitHub links rely on redirects. | Update the records' links, and switch on any GitHub link in Zenodo for the new account |
| Scripts on Node Beta | Several expect the folder ~/src/quantum-osiris/. | Keep the folder names. Change only each checkout's remote address |

Changing a checkout's remote address doesn't touch uncommitted or unpushed work. Don't reset, clean or re-clone the HORUS folders on Node Beta or the phone.

## Order of moves

Before each set I save a full copy of every repo in it (all branches and tags) to your project files. After each one I compare every branch and tag with `refs-before-move.tsv`, which has today's list.

**0. First.** Send GitHub Support the message about Actions and Copilot. Repos with test workflows wait for the answer, so the move can't look like a way around the block.

**1. Five standalone repos.** neon-branch-receipt-template, horus-android-ide, horurs-gemini-, https-github.com-quantum-osiris-horus and osiris-node-alpha-snapshot. They have no test workflows, and I found no site or package that uses them. The last three are private and stay private.
Way back: transfer them back to quantum-osiris.

**2. Eight clashing repos, updated in place.** dna-evolver and osiris-cybercontext first, because they have no workflows. After GitHub answers: osiris-governance, bridge, organism_sim, osiris-mobile-termux, osiris and osiris-android.
Way back: the old repos stay untouched, and today's list has the commit to go back to.

**3. Six repos with no clash.** osiris-qec, osiris-edge-bridge, intersect-multi-experiment-workflow, quantinuum-qccd-showcase, osiris-research-archive (private) and termux-app.
Way back: transfer back.

**4. dnalang-core and osiris-cli.** Rename the new account's copies to dnalang-core-2026-11 and osiris-cli-2026-11, then transfer. dnalang-core pull requests 21 and 22 come along if they are still open.
Way back: transfer back, then rename the copies back.

**5. horus.** Release the app fix and install it on the Fold, then transfer. Pull request 63 and issues 31, 32 and 36 come along.
Way back: transfer back.

**6. The sites.** quantum-ide, quantum-osiris-portfolio, quantumosiris-site (private), late-night-sage and late-night-sage-private (private). Reconnect Vercel right after each transfer and test with a preview before any merge. quantum-ide pull request 113 and portfolio pull request 5 come along.
Way back: transfer back and reconnect Vercel to the old address.

**7. Clean up.** The quantum-osiris profile repo, addresses in code and docs, citation files and Zenodo links. Then decide what happens to the old account.

## Steps only you can do on GitHub

1. Start each transfer: the repo's Settings, Danger Zone, Transfer, new owner devinphillipdavis.
2. Accept it from the email GitHub sends to the new account. It expires after one day.
3. Rename the new account's dnalang-core and osiris-cli copies, and un-archive its osiris.
4. Install the Vercel, Supabase and Claude apps on devinphillipdavis.
5. Reconnect the projects in Vercel, including the osiris-ef51 team. Vercel requires the repo's owner to do this.

## Steps that can't be undone, each needing its own yes

- Creating a new repo or fork at an old quantum-osiris address permanently ends that address's redirect.
- "Leave fork network" on osiris-android deletes its pull requests. This plan doesn't use it.
- Deleting any old repo loses the pull requests that stayed there.
- Closing quantum-osiris could break its redirects, pinned packages and paper links.

GitHub's terms allow one free account per person. I found four logins that look like yours: quantum-osiris, devinphillipdavis, osiris-dnalang (5 public repos) and autopoieses, which GitHub used in mail to your quantumosiris.com address. Settle which stay after the move.

## What I couldn't see

- Private repos on devinphillipdavis, osiris-dnalang or autopoieses. A private repo with the same name would block a transfer.
- Webhooks, repo secrets, deploy keys and installed apps. GitHub says webhooks, secrets and deploy keys stay with a transferred repo.
- The osiris-ef51 Vercel team, Zenodo's site, your other Gmail, and the folders on Node Beta and the phone.
- Release pages on the new account's copies.
- How Vercel handles a transferred repo in practice. I found the reconnect steps, not a promise that nothing breaks.

Main sources: GitHub's pages on transferring a repository, detaching a fork and its terms of service, and Vercel's page on GitHub projects.
