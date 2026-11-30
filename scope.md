---
title: "scope"
description: Run a scoping discussion and end with an exact change list for approval
argument-hint: <subject to scope>
doc-id: "mb-59097823"
updated: "2026-11-30"
---
# Scope

Subject: $ARGUMENTS

## Rules
- Scoping only. Create, edit or run nothing.
- Read every relevant file at its source before stating a fact.
- Stay within the subject. Introduce no new concepts.

## Steps
1. Read all source files for the subject (repos, task lists, spec sheets).
2. Investigate any anomaly fully: what it is, its function, why it changed, whether the change was right.
3. Decide every technical and design point as engineer.
4. Reply with labelled parts:
   - **Findings** (numbered).
   - **Warnings** (numbered, only if real).
   - **Plan** (numbered, dependency order, each step marked Claude or David).
   - **Questions** (numbered, intent only, each with recommendation and reason).
5. When David agrees, output the approval list:

| # | Repository | File (full path) | Exact change | New / replaces |
|---|---|---|---|---|

6. Ask: "Approve items 1–N?" Act only on express approval.
