import datetime as dt

import sqlite3
from pathlib import Path

import pandas as pd
import streamlit as st

st.set_page_config(page_title="Gamelles", page_icon="🍱", layout="centered")

# ---------- Réglages ----------
JOURS = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi"]
COULEURS = {1: "#2E9E4F", 2: "#F28C28"}  # Menu 1 = vert, Menu 2 = orange
EMOJI = {1: "🟢", 2: "🟠"}

SCHEMA_PG = """
CREATE TABLE IF NOT EXISTS entreprises (
    id SERIAL PRIMARY KEY,
    nom TEXT UNIQUE NOT NULL
);
CREATE TABLE IF NOT EXISTS menus (
    id SERIAL PRIMARY KEY,
    semaine DATE NOT NULL,
    jour INT NOT NULL CHECK (jour BETWEEN 0 AND 4),
    numero INT NOT NULL CHECK (numero IN (1, 2)),
    description TEXT NOT NULL,
    UNIQUE (semaine, jour, numero)
);
CREATE TABLE IF NOT EXISTS commandes (
    id SERIAL PRIMARY KEY,
    entreprise_id INT NOT NULL REFERENCES entreprises(id) ON DELETE CASCADE,
    semaine DATE NOT NULL,
    jour INT NOT NULL CHECK (jour BETWEEN 0 AND 4),
    numero INT NOT NULL CHECK (numero IN (1, 2)),
    quantite INT NOT NULL DEFAULT 0 CHECK (quantite >= 0),
    UNIQUE (entreprise_id, semaine, jour, numero)
);
"""
SCHEMA_SQLITE = SCHEMA_PG.replace("SERIAL PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT").replace("DATE NOT NULL", "TEXT NOT NULL")

def secret(nnom):
    try:
        return st.secrets.get(nom)
    except Exception:
        return None
    
DATABASE_URL = secret("DATABASE_URL")
USE_PG = bool(DATABASE_URL)
DB_PATH = Path("gamelles_local.db")
def run(sql, params=None, fetch=False):
    params = tuple(p.isoformat() if isinstance(p, dt.date) else p for p in (params or ()))
    if USE_PG:
        import psycopg2

        conn = psycopg2.connect(DATABASE_URL)
        try:
            with conn:
                with conn.cursor() as cur:
                    cur.execute(sql, params)
                    if fetch:
                        return cur.fetchall()
        finally:
            conn.close()
    else:
        conn = sqlite3.connect(DB_PATH)
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with conn:
                cur = conn.execute(sql.replace("%s", "?"), params)
                if fetch:
                    return cur.fetchall()
        finally:
            conn.close()


@st.cache_resource
def init_db():
    schema = SCHEMA_PG if USE_PG else SCHEMA_SQLITE
    for stmt in schema.split(";"):
        if stmt.strip():
            run(stmt)
    return True


# ---------- Utilitaires ----------
def pastille(numero, texte=None):
    texte = texte or f"Menu {numero}"
    return (
        f'<span style="background:{COULEURS[numero]};color:white;'
        f'padding:3px 10px;border-radius:12px;font-weight:600">{texte}</span>'
    )


def choisir_semaine():
    today = dt.date.today()
    # le week-end, on prépare la semaine suivante
    defaut = today + dt.timedelta(days=(7 - today.weekday())) if today.weekday() >= 5 else today
    d = st.date_input("Semaine (choisis n'importe quel jour)", defaut)
    lundi = d - dt.timedelta(days=d.weekday())
    st.caption(f"Semaine du {lundi.strftime('%d/%m/%Y')}")
    return lundi


def check_password():
    mdp = secret("ADMIN_PASSWORD")
    if not mdp:
        return True
    if st.session_state.get("ok"):
        return True
    saisi = st.text_input("Mot de passe", type="password")
    if saisi:
        if saisi == mdp:
            st.session_state["ok"] = True
            st.rerun()
        else:
            st.error("Mot de passe incorrect")
    return False


# ---------- Page 1 : menus ----------
def page_menus():
    st.header("🍽️ Menus de la semaine")
    semaine = choisir_semaine()
    rows = run("SELECT jour, numero, description FROM menus WHERE semaine=%s", (semaine,), fetch=True)
    existant = {(j, n): d for j, n, d in rows}

    with st.form("form_menus"):
        saisies = {}
        for j, nom in enumerate(JOURS):
            st.markdown(f"**{nom}**")
            for n in (1, 2):
                saisies[(j, n)] = st.text_input(
                    f"{EMOJI[n]} Menu {n}",
                    value=existant.get((j, n), ""),
                    key=f"menu_{semaine}_{j}_{n}",
                )
        if st.form_submit_button("Enregistrer les menus", type="primary", use_container_width=True):
            for (j, n), desc in saisies.items():
                if desc.strip():
                    run(
                        """INSERT INTO menus (semaine, jour, numero, description)
                           VALUES (%s,%s,%s,%s)
                           ON CONFLICT (semaine, jour, numero)
                           DO UPDATE SET description = EXCLUDED.description""",
                        (semaine, j, n, desc.strip()),
                    )
            st.success("Menus enregistrés ✅")


# ---------- Page 2 : commandes ----------
def page_commandes():
    st.header("📝 Saisie des commandes")
    semaine = choisir_semaine()

    with st.expander("➕ Ajouter une entreprise"):
        nouveau = st.text_input("Nom de l'entreprise", key="nouvelle_ent")
        if st.button("Ajouter"):
            if nouveau.strip():
                run(
                    "INSERT INTO entreprises (nom) VALUES (%s) ON CONFLICT DO NOTHING",
                    (nouveau.strip(),),
                )
                st.rerun()

    entreprises = run("SELECT id, nom FROM entreprises ORDER BY nom", fetch=True)
    if not entreprises:
        st.info("Ajoute d'abord une entreprise.")
        return
    noms = {nom: eid for eid, nom in entreprises}
    choix = st.selectbox("Entreprise", list(noms.keys()))
    eid = noms[choix]

    rows = run(
        "SELECT jour, numero, quantite FROM commandes WHERE entreprise_id=%s AND semaine=%s",
        (eid, semaine),
        fetch=True,
    )
    existant = {(j, n): q for j, n, q in rows}
    descs = {
        (j, n): d
        for j, n, d in run("SELECT jour, numero, description FROM menus WHERE semaine=%s", (semaine,), fetch=True)
    }

    with st.form("form_commandes"):
        saisies = {}
        for j, nom in enumerate(JOURS):
            st.markdown(f"**{nom}**")
            c1, c2 = st.columns(2)
            for col, n in zip((c1, c2), (1, 2)):
                with col:
                    saisies[(j, n)] = st.number_input(
                        f"{EMOJI[n]} Menu {n}",
                        min_value=0,
                        step=1,
                        value=int(existant.get((j, n), 0)),
                        key=f"q_{semaine}_{eid}_{j}_{n}",
                        help=descs.get((j, n), ""),
                    )
        if st.form_submit_button("Enregistrer", type="primary", use_container_width=True):
            for (j, n), q in saisies.items():
                run(
                    """INSERT INTO commandes (entreprise_id, semaine, jour, numero, quantite)
                       VALUES (%s,%s,%s,%s,%s)
                       ON CONFLICT (entreprise_id, semaine, jour, numero)
                       DO UPDATE SET quantite = EXCLUDED.quantite""",
                    (eid, semaine, j, n, int(q)),
                )
            st.success(f"Commandes de {choix} enregistrées ✅")


# ---------- Page 3 : tableau de bord ----------
def page_dashboard():
    st.header("📊 Tableau de bord")
    semaine = choisir_semaine()

    descs = {
        (j, n): d
        for j, n, d in run("SELECT jour, numero, description FROM menus WHERE semaine=%s", (semaine,), fetch=True)
    }
    totaux = {
        (j, n): int(q)
        for j, n, q in run(
            "SELECT jour, numero, SUM(quantite) FROM commandes WHERE semaine=%s GROUP BY jour, numero",
            (semaine,),
            fetch=True,
        )
    }

    total_semaine = sum(totaux.values())
    st.metric("Gamelles à préparer cette semaine", total_semaine)

    for j, nom in enumerate(JOURS):
        with st.container(border=True):
            st.subheader(nom)
            for n in (1, 2):
                qte = totaux.get((j, n), 0)
                st.markdown(
                    f"{pastille(n, f'{qte} × Menu {n}')} &nbsp; {descs.get((j, n), '—')}",
                    unsafe_allow_html=True,
                )

    st.subheader("Détail par entreprise")
    rows = run(
        """SELECT e.nom, c.jour, c.numero, c.quantite
           FROM commandes c JOIN entreprises e ON e.id = c.entreprise_id
           WHERE c.semaine=%s AND c.quantite > 0
           ORDER BY e.nom, c.jour, c.numero""",
        (semaine,),
        fetch=True,
    )
    if not rows:
        st.info("Aucune commande pour cette semaine.")
        return
    df = pd.DataFrame(rows, columns=["Entreprise", "jour", "numero", "quantite"])
    df["col"] = df.apply(lambda r: f"{JOURS[r['jour']][:3]} {EMOJI[r['numero']]}M{r['numero']}", axis=1)
    ordre = [f"{JOURS[j][:3]} {EMOJI[n]}M{n}" for j in range(5) for n in (1, 2)]
    pivot = df.pivot_table(index="Entreprise", columns="col", values="quantite", aggfunc="sum", fill_value=0)
    pivot = pivot.reindex(columns=[c for c in ordre if c in pivot.columns])
    st.dataframe(pivot, use_container_width=True)


# ---------- Main ----------
init_db()
if not USE_PG:
    st.sidebar.warning("Mode test : base SQLite locale")
if check_password():
    page = st.sidebar.radio("Menu", ["📊 Tableau de bord", "📝 Commandes", "🍽️ Menus"])
    if page.startswith("📊"):
        page_dashboard()
    elif page.startswith("📝"):
        page_commandes()
    else:
        page_menus()
