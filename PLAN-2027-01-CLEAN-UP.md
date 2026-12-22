**A plan for how we clean up esmporium from Jan 2027 onwards**

Ideally, throughout all of this our deployment keeps working i.e. we don't need too many breaking changes.
Let's see how realistic that is.
If we do need lots of breaking changes, we can always just not use the latest commit on the server
(and wait for an opportune time before switching to the latest version).

## Phase 0: deploy on server

AZ, ZN

- get the search and download stuff running on the server, using the https://github.com/esmporium/esmporium-scm-calibration-data repository
- over time, we'll tweak, update etc.
- but, we want to pause pushing these updates back into esmporium until this clean up is done (use monkey patching, local modules etc. in esmporium-scm-calibration-data in the meantime. Keep track of what we want to port back into esmporium int he esmporium-scm-calibration-data repo)

## Phase 1: PR reading

ZN, AZ

- we each make a file called `PR-REVIEW-[INITIAL].md` e.g. `PR-REVIEW-ZN.md`.
- every day for a week, we read around 12 PRs in 30 minutes (so we have to move quickly and focus on high level stuff, rather than details) and make notes in our file
- we then talk about our notes
- we put our consensus review in `PR-REVIEW-consensus.md`
- we work backwards, from most recent PRs to oldest so we don't make a bunch of comments on something that gets fixed 3 PRs later
- at the end of the week, we have a bunch of comments based on our reviews

## Phase 2: PR planning

ZN, AZ

- based on our review above, plan a series of PRs to fix everything we noticed

## Phase 3: PR enactment

ZN, (AZ)

- for each PR: create it, review it, then create the next PR
- repeat until the plan above is finished

## Phase 4: CI fixing PR

ZN, (AZ)

- create a PR that fixes our CI (i.e. gets it green)

## Phase 5: Merge everything

ZN, (AZ)

- merge everything into main
- at this point, everything we've worked on is in main

## Phase 6: High level docs

ZN, (AZ)

- use openscm-runner as inspiration for docs we want
    - e.g. architecture: rough shape of the implementation, key ideas
    - roadmap
    - testing (also a chance to revisit our tests, or at least make notes about what to change)
    - decisions
- as we go, use this doc writing to also target key parts of the API to review as we go along

## Phase 7: Tutorial docs

ZN, (AZ)

- how to do key things with esmporium
- as above, review the code the docs use as we go (helps us target the review at the code we care about most, rather than everything)

## Phase 8: Clean up the tests

ZN, (AZ)

- make the tests match our testing strategy
- clean up the tests, looking to remove duplication, things that are in the wrong place (e.g. unit tests in integration folders)
- will hopefully speed up CI
- we might need to add/remove CI jobs as part of this

## Phase 9: Clean up source code

ZN, (AZ)

This bit is probably optional.
It takes us from 'review the bits needed for docs/tests' to 'review everything'.
If we do it

- look for duplication and other things that can be streamlined/simplified
- look for comments in the code that say how the code works rather than why ('why' comments are helpful, 'how' comments are redundant, the code says how)
- review architecture to see if anything can be improved/simplified/disagrees with our architecture docs

## Phase 10: port changes needed based on experience with esmporium-scm-calibration-data

ZN, (AZ)

- plan out the PRs to port the changes we need back in
- for each PR: create it, review it, merge it
- repeat until everything we need is ported back in
- release, use released version (with all the functionality we need) in esmporium-scm-calibration-data
- update esmporium-scm-calibration-data to delete all the code which duplicates functionality that is now in esmporium

## Phase 11: back into 'normal' development mode

ZN, (AZ)

Hopefully at this point we can switch into a more 'normal' development mode:
responding to issues as they come up, PRs that fix one issue, rather than being 4 000 lines long,
adding features in response to a specific need etc.
