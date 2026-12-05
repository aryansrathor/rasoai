"""RasoAI web interface (Streamlit). Start the API first, then:

    streamlit run frontend/web_ui.py

The UI holds no recipe data of its own: everything comes from the FastAPI service,
which reads the SQLite database.
"""
import base64
import html
import os
import re

import requests
import streamlit as st

API = os.environ.get("RASOAI_API", "http://127.0.0.1:8000")
BROWSER_HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) RasoAI-student-project"}
PLACEHOLDER = "data:image/svg+xml;base64," + base64.b64encode(
    b'<svg xmlns="http://www.w3.org/2000/svg" width="640" height="420">'
    b'<rect width="100%" height="100%" fill="#EDE2CE"/>'
    b'<text x="50%" y="50%" font-size="96" text-anchor="middle" dominant-baseline="middle">'
    b'\xf0\x9f\x8d\xb2</text></svg>').decode()

st.set_page_config(page_title="RasoAI", page_icon="🍲", layout="wide")

st.markdown("""
<style>
.block-container {padding-top: 3.5rem; max-width: 1200px;}
.hero {background: linear-gradient(120deg, #B5461F, #E07B39); color: #fff7ea;
       padding: 1.4rem 1.8rem; border-radius: 18px; margin-bottom: 1.2rem;}
.hero h1 {margin: 0; font-size: 2.1rem; color: #fff7ea;}
.hero p {margin: .25rem 0 0; opacity: .92; font-size: 1.02rem;}
.thumb {width: 100%; aspect-ratio: 16/10; object-fit: cover; border-radius: 14px;
        display: block; box-shadow: 0 2px 8px rgba(60,30,10,.18);}
.cardname {font-weight: 700; margin: .45rem 0 .1rem; line-height: 1.25; height: 2.5em;
            overflow: hidden; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;}
.sub {color: #7a5a48; font-size: .85rem;}
.chip {display: inline-block; padding: .18rem .65rem; margin: 0 .3rem .3rem 0;
       border-radius: 999px; font-size: .82rem; background: #EDE2CE; color: #5a3a28;}
.chip.ok {background: #DDEBD3; color: #2f5a1e;}
.chip.miss {background: #F6D9CC; color: #8a2f10;}
.chip.diet {background: #F2E3A8; color: #6b5300;}
.title {font-size: 1.9rem; font-weight: 800; margin: 0 0 .3rem; line-height: 1.15;}
.desc {color: #4a3326; margin: .5rem 0 .8rem;}
.ing {margin: 0; padding-left: 1.1rem;}
.ing li {margin-bottom: .25rem;}
</style>
""", unsafe_allow_html=True)


# ---------- API helpers ----------

def call(method: str, path: str, **kwargs):
    """Call the API. Returns the response, or None if it is unreachable."""
    try:
        return requests.request(method, f"{API}{path}", timeout=15, **kwargs)
    except requests.RequestException:
        return None


def get_json(path: str, default, **params):
    resp = call("GET", path, params=params)
    return resp.json() if resp is not None and resp.ok else default


@st.cache_data(ttl=60, show_spinner=False)
def ingredient_options() -> list[str]:
    return [r["keyword"] for r in get_json("/ingredients", [], limit=5000)]


@st.cache_data(ttl=60, show_spinner=False)
def recipe_names() -> dict[int, str]:
    return {r["id"]: r["name"] for r in get_json("/recipes/names", [])}


@st.cache_data(ttl=60, show_spinner=False)
def filter_options() -> dict:
    return get_json("/filters", {"cuisine": [], "course": [], "diet": []})


@st.cache_data(show_spinner=False)
def search(ingredients: tuple, diet: str, course: str, limit: int) -> dict:
    """Cached so that clicking Save (which reruns the page) does not log another search."""
    resp = call("POST", "/chat", json={"ingredients": list(ingredients), "limit": limit,
                                       "diet": diet or None, "course": course or None})
    return resp.json() if resp is not None and resp.ok else {"found": False, "message": "Search failed."}


@st.cache_data(ttl=3600, show_spinner=False, max_entries=500)
def image_src(url: str | None) -> str:
    """Fetch the image here (server side) and embed it, so the browser never has to
    reach the image host itself. Falls back to a placeholder."""
    if not url:
        return PLACEHOLDER
    full = f"{API}{url}" if url.startswith("/") else url
    try:
        resp = requests.get(full, timeout=8, headers=BROWSER_HEADERS)
        kind = resp.headers.get("content-type", "")
        if resp.ok and kind.startswith("image"):
            return f"data:{kind};base64,{base64.b64encode(resp.content).decode()}"
    except requests.RequestException:
        pass
    return PLACEHOLDER


def steps_of(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text or "") if s.strip()]


def esc(value) -> str:
    return html.escape(str(value))


def chips(items, css: str = "") -> str:
    return "".join(f'<span class="chip {css}">{esc(i)}</span>' for i in items if i)


# ---------- Reusable pieces ----------

def toggle_favorite(recipe_id: int, saved: bool) -> None:
    call("DELETE" if saved else "POST", f"/favorites/{recipe_id}")


def minutes(value) -> str | None:
    if not value:
        return None
    return f"{value // 60} h {value % 60} min" if value >= 60 else f"{value} min"


def render_detail(recipe: dict, saved_ids: set, key: str, match: dict | None = None) -> None:
    """Full recipe view: photo, facts, ingredient match, ingredients, steps."""
    left, right = st.columns([1, 1.5], gap="large")
    left.markdown(f'<img class="thumb" src="{image_src(recipe.get("image_url"))}">',
                  unsafe_allow_html=True)
    with right:
        st.markdown(f'<div class="title">{esc(recipe["name"])}</div>', unsafe_allow_html=True)
        facts = [recipe.get("cuisine"), recipe.get("course"),
                 minutes(recipe.get("total_mins")),
                 f'Serves {recipe["servings"]}' if recipe.get("servings") else None]
        st.markdown(chips(facts) + chips([recipe.get("diet")], "diet"), unsafe_allow_html=True)
        if recipe.get("description"):
            st.markdown(f'<div class="desc">{esc(recipe["description"])}</div>',
                        unsafe_allow_html=True)
        if match:
            m1, m2 = st.columns(2)
            m1.metric("Ingredient coverage", f'{match["coverage"]:.0f}%')
            m2.metric("Match score", f'{match["score"]:.0f}')
            st.markdown(chips(match["matched"], "ok") + chips(match["missing"], "miss"),
                        unsafe_allow_html=True)
            if match["missing"]:
                st.caption("Green: you have it. Red: this recipe does not use it.")
        saved = recipe["id"] in saved_ids
        st.button("♥ Saved. Click to remove" if saved else "♡ Save recipe",
                  key=f"fav_{key}", on_click=toggle_favorite, args=(recipe["id"], saved),
                  type="secondary" if saved else "primary")
        if recipe.get("source_url"):
            st.markdown(f'[Original recipe ↗]({recipe["source_url"]})')

    ing_col, step_col = st.columns([1, 1.5], gap="large")
    with ing_col:
        st.subheader("Ingredients")
        lines = [l.strip() for l in (recipe.get("ingredients") or "").split("\n") if l.strip()]
        st.markdown('<ul class="ing">' + "".join(f"<li>{esc(l)}</li>" for l in lines) + "</ul>",
                    unsafe_allow_html=True)
    with step_col:
        head, toggle = st.columns([2, 1])
        head.subheader("Method")
        cook = toggle.toggle("Cook mode", key=f"cook_{key}", help="Tick off steps as you go")
        for i, step in enumerate(steps_of(recipe.get("instructions")), 1):
            if cook:
                st.checkbox(step, key=f"step_{key}_{i}")
            else:
                st.markdown(f"**{i}.** {step}")


def render_cards(items: list[dict], on_pick_key: str, selected: int | None = None) -> None:
    """Grid of small recipe cards. Each card has a View button that stores its position."""
    for start in range(0, len(items), 3):
        cols = st.columns(3, gap="medium")
        for col, (idx, item) in zip(cols, list(enumerate(items))[start:start + 3]):
            recipe = item["recipe"]
            with col:
                col.markdown(
                    f'<img class="thumb" src="{image_src(recipe.get("image_url"))}">'
                    f'<div class="cardname">{esc(recipe["name"])}</div>'
                    f'<div class="sub">{item["coverage"]:.0f}% of your ingredients'
                    f' · {esc(recipe.get("total_mins") and minutes(recipe["total_mins"]) or "")}</div>',
                    unsafe_allow_html=True)
                col.button("Viewing" if idx == selected else "View recipe",
                           key=f"{on_pick_key}_{idx}", disabled=idx == selected,
                           on_click=st.session_state.__setitem__, args=(on_pick_key, idx),
                           width="stretch")


# ---------- Page ----------

status = call("GET", "/")
if status is None or not status.ok:
    st.error(f"Cannot reach the API at {API}. Start it first:  "
             "`uvicorn backend.main:app --reload`")
    st.stop()
stats = status.json()
saved_ids = {r["id"] for r in get_json("/favorites", [])}
filters = filter_options()

st.markdown('<div class="hero"><h1>🍲 RasoAI</h1>'
            '<p>Tell us what is in your kitchen, or just type a dish name. '
            f'{stats["recipes"]:,} Indian recipes, stored in SQLite.</p></div>',
            unsafe_allow_html=True)

with st.sidebar:
    st.header("Filters")
    diet = st.selectbox("Diet", [""] + filters["diet"], format_func=lambda v: v or "Any")
    course = st.selectbox("Course", [""] + filters["course"], format_func=lambda v: v or "Any")
    how_many = st.slider("Recipes to show", 1, 9, 6)
    st.divider()
    st.caption("Database")
    st.markdown(f'**{stats["recipes"]:,}** recipes  \n**{stats["favorites"]}** saved  \n'
                f'**{stats["searches"]}** searches logged')

tab_ing, tab_name, tab_saved, tab_add, tab_hist = st.tabs(
    ["🥘 By ingredients", "🔎 By name", f"♥ Saved ({len(saved_ids)})", "➕ Add recipe", "🕑 History"])

# --- By ingredients: type-to-filter multiselect, live results ---
with tab_ing:
    options = ingredient_options()

    def use_example(words):
        st.session_state["ings"] = [w for w in words if w in options]

    chosen = st.multiselect(
        "What do you have? Start typing, e.g. “pan” shows paneer", options, key="ings",
        placeholder="Type an ingredient and pick from the list…")
    st.caption("Try: ")
    ex = st.columns(5)
    for col, words in zip(ex, [("paneer", "spinach"), ("potato", "onion", "tomato"),
                               ("chickpeas", "onion"), ("rice", "lentils"), ("egg", "onion")]):
        col.button(" + ".join(words), key="ex_" + words[0], on_click=use_example,
                   args=(words,), width="stretch")

    if chosen:
        result = search(tuple(chosen), diet, course, how_many)
        if not result["found"]:
            st.warning(result["message"] + " Try removing an ingredient or clearing the filters.")
        else:
            items = [{k: result[k] for k in ("coverage", "score", "matched", "missing", "recipe")},
                     *result["others"]]
            sig = (tuple(chosen), diet, course)
            if st.session_state.get("sig") != sig:
                st.session_state["sig"], st.session_state["pick"] = sig, 0
            pick = min(st.session_state.get("pick", 0), len(items) - 1)
            st.subheader(f"{len(items)} best matches")
            render_cards(items, "pick", pick)
            st.divider()
            render_detail(items[pick]["recipe"], saved_ids, f"ing{pick}", items[pick])
    else:
        st.info("Pick one or more ingredients and matching recipes appear instantly.")

# --- By name: type-to-filter selectbox ---
with tab_name:
    names = recipe_names()
    rid = st.selectbox("Recipe name. Start typing to search", list(names), index=None,
                       format_func=names.get, placeholder="e.g. Palak Paneer", key="name_pick")
    if rid is None:
        st.info("Type part of a dish name, for example “biryani”, and choose it from the list.")
    else:
        resp = call("GET", f"/recipes/{rid}")
        if resp is not None and resp.ok:
            render_detail(resp.json(), saved_ids, f"name{rid}")

# --- Saved recipes (a table in the database) ---
with tab_saved:
    favourites = get_json("/favorites", [])
    if not favourites:
        st.info("Nothing saved yet. Press “Save recipe” on any recipe and it is stored in the database.")
    for fav in favourites:
        with st.expander(f'{fav["name"]}  ·  {fav.get("cuisine") or ""}'):
            render_detail(fav, saved_ids, f"fav{fav['id']}")

# --- Add recipe ---
with tab_add:
    st.write("New recipes go straight into the database and can be found immediately.")
    with st.form("add_recipe", clear_on_submit=True):
        name = st.text_input("Recipe name *")
        c1, c2, c3 = st.columns(3)
        cuisine = c1.text_input("Cuisine")
        course_in = c2.text_input("Course")
        diet_in = c3.text_input("Diet")
        t1, t2, t3 = st.columns(3)
        prep = t1.number_input("Prep (min)", 0, 1000, 0)
        cook = t2.number_input("Cook (min)", 0, 1000, 0)
        serves = t3.number_input("Servings", 0, 100, 0)
        image_url = st.text_input("Image URL (optional)")
        description = st.text_area("Short description", height=70)
        ingredients_in = st.text_area("Ingredients * (one per line)", height=140)
        instructions_in = st.text_area("Instructions *", height=140)
        if st.form_submit_button("Save recipe", type="primary"):
            payload = {"name": name.strip(), "ingredients": ingredients_in.strip(),
                       "instructions": instructions_in.strip(),
                       "description": description.strip() or None,
                       "cuisine": cuisine.strip() or None, "course": course_in.strip() or None,
                       "diet": diet_in.strip() or None, "prep_mins": prep or None,
                       "cook_mins": cook or None,
                       "total_mins": (prep + cook) or None, "servings": serves or None,
                       "image_path": image_url.strip() or None}
            resp = call("POST", "/recipes", json=payload)
            if resp is None:
                st.error("API unreachable.")
            elif resp.status_code == 201:
                st.cache_data.clear()
                st.success("Saved. It is now searchable.")
            elif resp.status_code == 409:
                st.warning("A recipe with this name already exists.")
            else:
                st.error("Name, ingredients and instructions are required, and the "
                         "ingredients must contain real ingredient words.")

# --- History (search_log table) ---
with tab_hist:
    history = get_json("/history", [], limit=25)
    if not history:
        st.info("No searches yet.")
    else:
        st.dataframe(history, width="stretch", hide_index=True)
