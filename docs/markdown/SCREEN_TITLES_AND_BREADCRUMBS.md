# Screen titles and breadcrumbs (standing rule, Requirement 06)

**Every custom screen has a human-readable, translated title and correctly linked breadcrumbs. Technical model names,
record identifiers (`model,id`), XML IDs and Python class names never appear in end-user navigation.**

## Why it happened

Odoo titles a form (and its breadcrumb) with the record's `display_name`. A model without a name field and without its
own `_compute_display_name` gets Odoo's fallback `"<model>,<id>"` — measured as `ncollection.fin.appearance,1` on
Settings > Financial Appearance. A scan of the platform found 26 such models.

## How it is enforced

* `ncollection_core/models/screen_title.py` (the data source, once for every model): a record — new or saved — of a
  model with no name is titled by its model's description (`ir.model`, translated). Only Odoo's exact fallback string
  is replaced; a model that computes its own title keeps it.
* `ncollection_core/tests/test_screen_titles.py` walks every installed model with no name field and fails if any
  record is titled `model,id`. A new model is covered without anyone remembering it.
* Navigation server actions carry a group (Requirement 07): a Settings button opens its screen and the breadcrumb
  reads *Home / Settings / Financial Appearance*, each level clickable (verified in the browser, Arabic UI).

## For a new screen

1. Give the model a `_description` that reads as a title (no vendor prefix), and a name field or `_rec_name` when a
   record has a natural name.
2. Name the window / server action as the user calls the screen; give a navigation server action `group_ids`.
3. Never hide a bad breadcrumb with CSS: fix the record's title.
