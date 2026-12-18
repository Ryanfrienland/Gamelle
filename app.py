import datetime as dt
import hmac
from contextlib import contextmanager
from html import escape

import pandas as pd
import psycopg2
import streamlit as st
from psycopg2.pool import ThreadedConnectionPool

st.set_page_config(
    page_title="Gamelles",
    page_icon="🍱",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# =====================================================================
# Réglages
# =====================================================================
JOURS = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi"]
MOIS = [
    "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
]
MENUS = (1, 2)
COULEURS = {1: "#2E9E4F", 2: "#F28C28"}
EMOJI = {1: "🟢", 2: "🟠"}
LIBELLE = {n: f"{EMOJI[n]} Menu {n}" for n in MENUS}

CSS = """
<style>
.block-container { max-width: 1200px; padding-top: 2.2rem; }
[data-testid="stSidebar"], [data-testid="collapsedControl"],
[data-testid="stSidebarCollapsedControl"] { display: none; }
h1 { padding-bottom: 0; }

.semaine { text-align: center; line-height: 1.25; padding-top: .15rem; }
.semaine b { font-size: 1.05rem; }
.semaine span { opacity: .65; font-size: .9rem; }

.jour-carte {
    border: 1px solid rgba(128,128,128,.28);
    border-radius: 10px;
    padding: .9rem 1rem 1rem;
    height: 100%;
}
.jour-carte.aujourdhui { border: 2px solid #2E9E4F; }
.jour-carte .titre { font-weight: 700; font-size: 1.05rem; margin-bottom: .7rem; }
.jour-carte .titre span { font-weight: 400; opacity: .6; margin-left: .35rem; font-size: .9rem; }
.jour-carte .ligne { margin-bottom: .7rem; }
.jour-carte .plat { opacity: .75; font-size: .85rem; margin-top: .25rem; }
.jour-carte .total { border-top: 1px solid rgba(128,128,128,.25); padding-top: .5rem; font-size: .9rem; }

.pastille {
    display: inline-block; color: #fff; font-weight: 600;
    padding: 2px 10px; border-radius: 999px; font-size: .88rem;
}
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS entreprises (
           id SERIAL PRIMARY KEY,
           nom TEXT NOT NULL UNIQUE)""",
    """CREATE TABLE IF NOT EXISTS menus (
           semaine DATE NOT NULL,
           jour SMALLINT NOT NULL,
           numero SMALLINT NOT NULL,
           description TEXT NOT NULL,
           PRIMARY KEY (semaine, jour, numero))""",
    """CREATE TABLE IF NOT EXISTS commandes (
           entreprise_id INT NOT NULL REFERENCES entreprises(id) ON DELETE CASCADE,
           semaine DATE NOT NULL,
           jour SMALLINT NOT NULL,
           numero SMALLINT NOT NULL,
           quantite INT NOT NULL DEFAULT 0 CHECK (quantite >= 0),
           PRIMARY KEY (entreprise_id, semaine, jour, numero))""",
]


# =====================================================================
# Base de données
# =====================================================================
def secret(nom):
    try:
        return st.secrets.get(nom)
    except Exception:
        return None


DATABASE_URL = secret("DATABASE_URL")
if not DATABASE_URL:
    st.error("DATABASE_URL est absent des secrets Streamlit.")
    st.stop()


@st.cache_resource
def pool():
    return ThreadedConnectionPool(1, 5, DATABASE_URL)


@contextmanager
def connexion():
    p = pool()
    conn = p.getconn()
    try:
        yield conn
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        p.putconn(conn, close=bool(conn.closed))


def requete(sql, params=()):
    """Lecture. Réessaie une fois si la connexion a expiré."""
    for essai in (1, 2):
        try:
            with connexion() as conn, conn.cursor() as cur:
                cur.execute(sql, params)
                return cur.fetchall()
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            if essai == 2:
                raise


def ecrire(*operations):
    """Écriture. Chaque opération est (sql, [params, ...]).
    Tout est exécuté dans une seule transaction."""
    for essai in (1, 2):
        try:
            with connexion() as conn, conn.cursor() as cur:
                for sql, lots in operations:
                    if lots:
                        cur.executemany(sql, lots)
            return
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            if essai == 2:
                raise


@st.cache_resource
def init_db():
    try:
        for sql in SCHEMA:
            ecrire((sql, [()]))
    except Exception:
        pass  # tables déjà là ou droits limités : on continue
    return True


init_db()


# =====================================================================
# Outils
# =====================================================================
def flash(message):
    st.session_state["_flash"] = message


def apres_ecriture(message):
    """Rafraîchit les grilles de saisie et affiche une confirmation."""
    st.session_state["v"] = st.session_state.get("v", 0) + 1
    flash(message)
    st.rerun()


def version():
    return st.session_state.get("v", 0)


def lundi_de(d):
    return d - dt.timedelta(days=d.weekday())


def libelle_semaine(lundi):
    fin = lundi + dt.timedelta(days=4)
    if lundi.month == fin.month:
        plage = f"{lundi.day} au {fin.day} {MOIS[fin.month - 1]} {fin.year}"
    else:
        plage = f"{lundi.day} {MOIS[lundi.month - 1]} au {fin.day} {MOIS[fin.month - 1]} {fin.year}"
    return lundi.isocalendar()[1], plage


def texte(valeur):
    return "" if pd.isna(valeur) else str(valeur).strip()


def pastille(numero, contenu):
    return f'<span class="pastille" style="background:{COULEURS[numero]}">{escape(contenu)}</span>'


def charger_menus(semaine):
    rows = requete("SELECT jour, numero, description FROM menus WHERE semaine=%s", (semaine,))
    return {(j, n): d for j, n, d in rows}


# =====================================================================
# Accès et navigation
# =====================================================================
def check_password():
    mdp = secret("ADMIN_PASSWORD")
    if not mdp or st.session_state.get("ok"):
        return True
    _, centre, _ = st.columns([1, 1, 1])
    with centre:
        st.title("🍱 Gamelles")
        with st.form("connexion"):
            saisi = st.text_input("Mot de passe", type="password")
            valide = st.form_submit_button("Se connecter", type="primary")
        if valide:
            if hmac.compare_digest(saisi.encode(), str(mdp).encode()):
                st.session_state["ok"] = True
                st.rerun()
            st.error("Mot de passe incorrect.")
    return False


def definir_semaine(d):
    st.session_state["lundi"] = lundi_de(d)
    st.session_state["date_saut"] = st.session_state["lundi"]


def semaine_par_defaut():
    t = dt.date.today()
    return t + dt.timedelta(days=7 - t.weekday()) if t.weekday() >= 5 else t


def decaler(n):
    definir_semaine(st.session_state["lundi"] + dt.timedelta(weeks=n))


def barre_semaine():
    if "lundi" not in st.session_state:
        definir_semaine(semaine_par_defaut())
    lundi = st.session_state["lundi"]
    numero, plage = libelle_semaine(lundi)

    c_prec, c_lib, c_suiv, c_auj, c_date = st.columns([0.6, 3, 0.6, 1.3, 0.7])
    c_prec.button("◀", on_click=decaler, args=(-1,), help="Semaine précédente")
    c_lib.markdown(
        f'<div class="semaine"><b>Semaine {numero}</b><br><span>{plage}</span></div>',
        unsafe_allow_html=True,
    )
    c_suiv.button("▶", on_click=decaler, args=(1,), help="Semaine suivante")
    c_auj.button("Cette semaine", on_click=lambda: definir_semaine(semaine_par_defaut()))
    with c_date.popover("📅"):
        st.date_input(
            "Aller à la semaine du",
            key="date_saut",
            on_change=lambda: definir_semaine(st.session_state["date_saut"]),
        )
    return lundi


# =====================================================================
# Page : menus
# =====================================================================
def page_menus(semaine):
    existant = charger_menus(semaine)
    colonnes = [LIBELLE[n] for n in MENUS]

    df = pd.DataFrame(
        {
            "Jour": JOURS,
            **{LIBELLE[n]: [existant.get((j, n), "") for j in range(5)] for n in MENUS},
        }
    )
    edite = st.data_editor(
        df,
        hide_index=True,
        disabled=["Jour"],
        key=f"menus_{semaine}_{version()}",
        column_config={
            LIBELLE[n]: st.column_config.TextColumn(LIBELLE[n], width="large", max_chars=150)
            for n in MENUS
        },
    )
    modifie = [[texte(x) for x in r] for r in edite[colonnes].values.tolist()] != df[colonnes].values.tolist()

    c1, c2, _ = st.columns([1, 1.6, 3])
    if c1.button("Enregistrer les menus", type="primary", disabled=not modifie):
        a_enregistrer, a_supprimer = [], []
        for j in range(5):
            for n in MENUS:
                desc = texte(edite.iloc[j][LIBELLE[n]])
                if desc:
                    a_enregistrer.append((semaine, j, n, desc))
                else:
                    a_supprimer.append((semaine, j, n))
        ecrire(
            ("DELETE FROM menus WHERE semaine=%s AND jour=%s AND numero=%s", a_supprimer),
            (
                """INSERT INTO menus (semaine, jour, numero, description)
                   VALUES (%s,%s,%s,%s)
                   ON CONFLICT (semaine, jour, numero)
                   DO UPDATE SET description = EXCLUDED.description""",
                a_enregistrer,
            ),
        )
        apres_ecriture("Menus enregistrés")

    if c2.button(
        "Reprendre la semaine précédente",
        disabled=bool(existant),
        help="Disponible quand la semaine est encore vide.",
    ):
        ecrire(
            (
                """INSERT INTO menus (semaine, jour, numero, description)
                   SELECT %s, jour, numero, description FROM menus WHERE semaine=%s
                   ON CONFLICT (semaine, jour, numero)
                   DO UPDATE SET description = EXCLUDED.description""",
                [(semaine, semaine - dt.timedelta(weeks=1))],
            )
        )
        apres_ecriture("Menus repris de la semaine précédente")

    if modifie:
        st.caption("Modifications non enregistrées.")


# =====================================================================
# Page : commandes
# =====================================================================
def gestion_entreprises(entreprises, ouvert=False):
    with st.expander("Gérer les entreprises", expanded=ouvert):
        with st.form("ajout_entreprise", clear_on_submit=True):
            nom = st.text_input("Nom de la nouvelle entreprise")
            if st.form_submit_button("Ajouter l'entreprise") and nom.strip():
                ecrire(
                    ("INSERT INTO entreprises (nom) VALUES (%s) ON CONFLICT DO NOTHING", [(nom.strip(),)])
                )
                flash(f"{nom.strip()} ajoutée")
                st.rerun()

        if entreprises:
            st.divider()
            cible = st.selectbox(
                "Supprimer une entreprise",
                [n for _, n in entreprises],
                index=None,
                placeholder="Choisir une entreprise",
            )
            if cible:
                confirme = st.checkbox(f"Supprimer {cible} et toutes ses commandes")
                if st.button("Supprimer", disabled=not confirme):
                    eid = next(i for i, n in entreprises if n == cible)
                    ecrire(
                        ("DELETE FROM commandes WHERE entreprise_id=%s", [(eid,)]),
                        ("DELETE FROM entreprises WHERE id=%s", [(eid,)]),
                    )
                    flash(f"{cible} supprimée")
                    st.rerun()


def page_commandes(semaine):
    entreprises = requete("SELECT id, nom FROM entreprises ORDER BY nom")
    if not entreprises:
        st.info("Aucune entreprise pour le moment. Ajoute la première pour saisir des commandes.")
        gestion_entreprises(entreprises, ouvert=True)
        return

    noms = {nom: eid for eid, nom in entreprises}
    choix = st.selectbox("Entreprise", list(noms))
    eid = noms[choix]

    cmd = {
        (j, n): int(q)
        for j, n, q in requete(
            "SELECT jour, numero, quantite FROM commandes WHERE entreprise_id=%s AND semaine=%s",
            (eid, semaine),
        )
    }
    menus = charger_menus(semaine)
    colonnes = [LIBELLE[n] for n in MENUS]

    au_menu = [
        " / ".join(f"{EMOJI[n]} {menus[(j, n)]}" for n in MENUS if (j, n) in menus) or "Menu non défini"
        for j in range(5)
    ]
    df = pd.DataFrame(
        {
            "Jour": JOURS,
            **{LIBELLE[n]: [cmd.get((j, n), 0) for j in range(5)] for n in MENUS},
            "Au menu": au_menu,
        }
    )
    edite = st.data_editor(
        df,
        hide_index=True,
        disabled=["Jour", "Au menu"],
        key=f"cmd_{semaine}_{eid}_{version()}",
        column_config={
            **{
                LIBELLE[n]: st.column_config.NumberColumn(
                    LIBELLE[n], min_value=0, max_value=999, step=1, format="%d", required=True
                )
                for n in MENUS
            },
            "Au menu": st.column_config.TextColumn("Au menu", width="large"),
        },
    )
    quantites = edite[colonnes].fillna(0).astype(int)
    modifie = quantites.values.tolist() != df[colonnes].values.tolist()
    total = int(quantites.values.sum())

    st.markdown(f"**{total}** gamelles pour {choix} cette semaine.")

    c1, c2, _ = st.columns([1, 1.6, 3])
    if c1.button("Enregistrer", type="primary", disabled=not modifie):
        a_enregistrer, a_supprimer = [], []
        for j in range(5):
            for n in MENUS:
                q = int(quantites.at[j, LIBELLE[n]])
                if q > 0:
                    a_enregistrer.append((eid, semaine, j, n, q))
                else:
                    a_supprimer.append((eid, semaine, j, n))
        ecrire(
            (
                "DELETE FROM commandes WHERE entreprise_id=%s AND semaine=%s AND jour=%s AND numero=%s",
                a_supprimer,
            ),
            (
                """INSERT INTO commandes (entreprise_id, semaine, jour, numero, quantite)
                   VALUES (%s,%s,%s,%s,%s)
                   ON CONFLICT (entreprise_id, semaine, jour, numero)
                   DO UPDATE SET quantite = EXCLUDED.quantite""",
                a_enregistrer,
            ),
        )
        apres_ecriture(f"Commandes de {choix} enregistrées")

    if c2.button(
        "Reprendre la semaine précédente",
        disabled=any(cmd.values()),
        help="Disponible quand cette entreprise n'a encore rien commandé cette semaine.",
    ):
        ecrire(
            (
                """INSERT INTO commandes (entreprise_id, semaine, jour, numero, quantite)
                   SELECT entreprise_id, %s, jour, numero, quantite
                   FROM commandes WHERE entreprise_id=%s AND semaine=%s
                   ON CONFLICT (entreprise_id, semaine, jour, numero)
                   DO UPDATE SET quantite = EXCLUDED.quantite""",
                [(semaine, eid, semaine - dt.timedelta(weeks=1))],
            )
        )
        apres_ecriture(f"Commandes de {choix} reprises de la semaine précédente")

    if modifie:
        st.caption("Modifications non enregistrées.")

    st.write("")
    gestion_entreprises(entreprises)


# =====================================================================
# Page : tableau de bord
# =====================================================================
def page_dashboard(semaine):
    menus = charger_menus(semaine)
    totaux = {
        (j, n): int(q)
        for j, n, q in requete(
            "SELECT jour, numero, SUM(quantite) FROM commandes WHERE semaine=%s GROUP BY jour, numero",
            (semaine,),
        )
    }
    total = sum(totaux.values())
    if total == 0:
        st.info("Aucune commande cette semaine. Elles apparaîtront ici dès la première saisie.")
        return

    nb_entreprises = requete(
        "SELECT COUNT(DISTINCT entreprise_id) FROM commandes WHERE semaine=%s AND quantite>0",
        (semaine,),
    )[0][0]

    kpis = [("Gamelles à préparer", total)]
    kpis += [(LIBELLE[n], sum(q for (_, m), q in totaux.items() if m == n)) for n in MENUS]
    kpis += [("Entreprises servies", nb_entreprises)]
    for col, (label, valeur) in zip(st.columns(len(kpis)), kpis):
        with col.container(border=True):
            st.metric(label, valeur)

    st.write("")
    today = dt.date.today()
    for j, col in enumerate(st.columns(5)):
        date_j = semaine + dt.timedelta(days=j)
        classe = "jour-carte aujourdhui" if date_j == today else "jour-carte"
        lignes = ""
        for n in MENUS:
            qte = totaux.get((j, n), 0)
            plat = escape(menus.get((j, n), "Menu non défini"))
            lignes += (
                f'<div class="ligne">{pastille(n, f"{qte} × Menu {n}")}'
                f'<div class="plat">{plat}</div></div>'
            )
        total_jour = sum(totaux.get((j, n), 0) for n in MENUS)
        col.markdown(
            f'<div class="{classe}">'
            f'<div class="titre">{JOURS[j]}<span>{date_j:%d/%m}</span></div>'
            f"{lignes}"
            f'<div class="total">Total du jour : <b>{total_jour}</b></div>'
            f"</div>",
            unsafe_allow_html=True,
        )

    st.write("")
    st.subheader("Détail par entreprise")
    rows = requete(
        """SELECT e.nom, c.jour, c.numero, c.quantite
           FROM commandes c JOIN entreprises e ON e.id = c.entreprise_id
           WHERE c.semaine=%s AND c.quantite > 0
           ORDER BY e.nom""",
        (semaine,),
    )
    df = pd.DataFrame(rows, columns=["Entreprise", "jour", "numero", "quantite"])
    df["col"] = [f"{JOURS[j][:3]} {EMOJI[n]}M{n}" for j, n in zip(df["jour"], df["numero"])]
    ordre = [f"{JOURS[j][:3]} {EMOJI[n]}M{n}" for j in range(5) for n in MENUS]

    pivot = df.pivot_table(
        index="Entreprise", columns="col", values="quantite", aggfunc="sum", fill_value=0
    )
    pivot = pivot.reindex(columns=[c for c in ordre if c in pivot.columns])
    pivot["Total"] = pivot.sum(axis=1)
    pivot.loc["TOTAL"] = pivot.sum()

    st.dataframe(pivot)
    st.download_button(
        "Exporter en CSV",
        pivot.to_csv(sep=";").encode("utf-8-sig"),
        file_name=f"gamelles_{semaine}.csv",
        mime="text/csv",
    )


# =====================================================================
# Application
# =====================================================================
PAGES = {
    "🍽️ Menus": page_menus,
    "📝 Commandes": page_commandes,
    "📊 Tableau de bord": page_dashboard,
}

if check_password():
    message = st.session_state.pop("_flash", None)
    if message:
        st.toast(message, icon="✅")

    titre, nav = st.columns([1.2, 3])
    titre.title("🍱 Gamelles")
    page = nav.radio(
        "Navigation",
        list(PAGES),
        index=2,
        horizontal=True,
        label_visibility="collapsed",
        key="page",
    )

    semaine = barre_semaine()
    st.divider()
    PAGES[page](semaine)
