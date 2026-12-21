# The team and the boards

Who owns which board and how the team works: the starting text of the team page. The
agents' kit (its "Team and boards") and `get_contract` read this file
(`TEAM_FILE=docs/TEAM.md`) until an admin saves the page (the gear, **Team page**). There,
replace every example below (Ann Example, Ivan Example, `general`) with the team's own,
keep the three headings and the table columns, and Save: no commit, no deploy.

## People

| Person | Role | Owns | Executes |
|---|---|---|---|
| Ann Example (`@ann_example`) | team lead; admin of this tracker | **General** board | planning |
| Ivan Example (`@ivan_example`) | designer | - | design tasks on any board |

## Boards

| Board | Slug | What goes there | Owner (creates and prioritises) |
|---|---|---|---|
| General | `general` | everything until the team splits it | Ann Example |

## Agent rules

`get_contract` adds these to its rules.

- A task goes on the board of its direction; when no direction fits, `general`.
- An agent acts for its own person only and assigns people only when told to.
