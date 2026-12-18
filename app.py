import datetime as dt
import hmac
import secrets
from contextlib import contextmanager
from html import escape
from zoneinfo import ZoneInfo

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
TZ = ZoneInfo("Africa/Douala")
JOURS = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi"]
JOURS_7 = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = [
    "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
]
MENUS = (1, 2)
COULEURS = {1: "#2E9E4F", 2: "#F28C28"}
EMOJI = {1: "🟢", 2: "🟠"}
LIBELLE = {n: f"{EMOJI[n]} Menu {n}" for n in MENUS}
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # sans 0/O/1/I pour éviter les confusions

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
    # --- nouveautés : accès par entreprise + publication des menus ---
    "ALTER TABLE entreprises ADD COLUMN IF NOT EXISTS code TEXT",
    "CREATE UNIQUE INDEX IF NOT EXISTS entreprises_code_idx ON entreprises (code)",
    """CREATE TABLE IF NOT EXISTS semaines (
           semaine DATE PRIMARY KEY,
           publiee BOOLEAN NOT NULL DEFAULT FALSE,
           limite TIMESTAMP)""",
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
ADMIN_PASSWORD = secret("ADMIN_PASSWORD")
if not DATABASE_URL:
    st.error("DATABASE_URL est absent des secrets Streamlit.")
    st.stop()
if not ADMIN_PASSWORD:
    st.error(
        "ADMIN_PASSWORD est absent des secrets Streamlit. "
        "Il est obligatoire : sans lui, les entreprises auraient un accès administrateur."
    )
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


def nouveau_code():
    return "".join(secrets.choice(ALPHABET) for _ in range(6))


@st.cache_resource
def init_db():
    for sql in SCHEMA:
        try:
            ecrire((sql, [()]))
        except Exception:
            pass  # déjà en place ou droits limités : on continue
    try:  # codes d'accès pour les entreprises déjà existantes
        for (eid,) in requete("SELECT id FROM entreprises WHERE code IS NULL"):
            ecrire(("UPDATE entreprises SET code=%s WHERE id=%s", [(nouveau_code(), eid)]))
    except Exception:
        pass
    return True


init_db()


# =====================================================================
# Outils
# =====================================================================
def maintenant():
    return dt.datetime.now(TZ).replace(tzinfo=None)


def aujourdhui():
    return maintenant().date()


def flash(message, icone="✅"):
    st.session_state["_flash"] = (message, icone)


def version():
    return st.session_state.get("v", 0)


def apres_ecriture(message):
    """Rafraîchit les grilles de saisie et affiche une confirmation."""
    st.session_state["v"] = version() + 1
    flash(message)
    st.rerun()


def lundi_de(d):
    return d - dt.timedelta(days=d.weekday())


def fmt_dt(d):
    return f"{JOURS_7[d.weekday()]} {d.day} {MOIS[d.month - 1]} à {d:%H:%M}"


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


def etat_semaine(semaine):
    """(menus publiés ?, date limite ou None)"""
    r = requete("SELECT publiee, limite FROM semaines WHERE semaine=%s", (semaine,))
    return (bool(r[0][0]), r[0][1]) if r else (False, None)


def commandes_ouvertes(semaine):
    """(ouvert ?, message) : règle unique appliquée à l'affichage ET à l'enregistrement."""
    publiee, limite = etat_semaine(semaine)
    if not publiee:
        return False, "Les menus de cette semaine ne sont pas encore publiés."
    if semaine + dt.timedelta(days=4) < aujourdhui():
        return False, "Cette semaine est terminée."
    if limite and maintenant() > limite:
        return False, f"Les commandes ont fermé le {fmt_dt(limite)}."
    if limite:
        return True, f"Commandes ouvertes jusqu'au {fmt_dt(limite)}."
    return True, "Commandes ouvertes."


# =====================================================================
# Accès : un code unique, le rôle en découle
# =====================================================================
def identifier_entreprise(code):
    rows = requete("SELECT id, nom FROM entreprises WHERE code=%s", (code.strip().upper(),))
    if rows:
        return {"role": "entreprise", "eid": rows[0][0], "nom": rows[0][1]}
    return None


def identifier(code):
    if hmac.compare_digest(code.encode(), str(ADMIN_PASSWORD).encode()):
        return {"role": "admin"}
    return identifier_entreprise(code)


def deconnecter():
    st.session_state.pop("user", None)
    st.session_state.pop("lundi", None)
    st.query_params.clear()


def connecte():
    # Lien personnel d'une entreprise : https://…/?code=XXXXXX (jamais valable pour l'admin)
    if "user" not in st.session_state:
        code = st.query_params.get("code")
        if code:
            u = identifier_entreprise(code)
            if u:
                st.session_state["user"] = u

    user = st.session_state.get("user")
    if user and user["role"] == "entreprise":
        if not requete("SELECT 1 FROM entreprises WHERE id=%s", (user["eid"],)):
            deconnecter()  # entreprise supprimée entre-temps
            user = None
    if user:
        return user

    _, centre, _ = st.columns([1, 1, 1])
    with centre:
        st.title("🍱 Gamelles")
        with st.form("connexion"):
            saisi = st.text_input("Code d'accès", type="password")
            valide = st.form_submit_button("Se connecter", type="primary")
        if valide:
            u = identifier(saisi) if saisi else None
            if u:
                st.session_state["user"] = u
                st.rerun()
            st.error("Code incorrect. Vérifie le code reçu de ton restaurateur.")
    return None


# =====================================================================
# Semaine
# =====================================================================
def definir_semaine(d):
    st.session_state["lundi"] = lundi_de(d)
    st.session_state["date_saut"] = st.session_state["lundi"]


def semaine_par_defaut():
    t = aujourdhui()
    if t.weekday() >= 5:
        t += dt.timedelta(days=7 - t.weekday())
    user = st.session_state.get("user")
    if user and user["role"] == "entreprise":
        # Une entreprise arrive directement sur la semaine à commander, si elle est publiée.
        suivante = lundi_de(t) + dt.timedelta(weeks=1)
        if etat_semaine(suivante)[0]:
            return suivante
    return t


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
    c_auj.button("Aujourd'hui", on_click=lambda: definir_semaine(semaine_par_defaut()))
    with c_date.popover("📅"):
        st.date_input(
            "Aller à la semaine du",
            key="date_saut",
            on_change=lambda: definir_semaine(st.session_state["date_saut"]),
        )
    return lundi


# =====================================================================
# Saisie des quantités (commune à l'admin et aux entreprises)
# =====================================================================
def grille_commandes(semaine, eid, nom, admin):
    publiee, _ = etat_semaine(semaine)
    ouvert, message = commandes_ouvertes(semaine)

    if not admin and not publiee:
        st.info(message + " Reviens un peu plus tard.")
        return

    if admin:
        st.caption(f"{message} (Mode admin : tu peux modifier même si c'est fermé.)")
    elif ouvert:
        st.success(message)
    else:
        st.warning(message + " Tu peux consulter ta commande mais plus la modifier.")
    editable = admin or ouvert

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
        disabled=["Jour", "Au menu"] if editable else True,
        key=f"cmd_{semaine}_{eid}_{version()}",
        column_config={
            **{
                LIBELLE[n]: st.column_config.NumberColumn(
                    LIBELLE[n],
                    min_value=0,
                    max_value=999,
                    step=1,
                    format="%d",
                    required=True,
                    help="Nombre d'employés qui prennent ce menu",
                )
                for n in MENUS
            },
            "Au menu": st.column_config.TextColumn("Au menu", width="large"),
        },
    )
    quantites = edite[colonnes].fillna(0).astype(int)
    modifie = quantites.values.tolist() != df[colonnes].values.tolist()
    total = int(quantites.values.sum())
    st.markdown(f"**{total}** gamelles au total pour la semaine.")

    if not editable:
        return

    c1, c2, _ = st.columns([1, 1.6, 3])
    if c1.button("Enregistrer", type="primary", disabled=not modifie):
        if not admin and not commandes_ouvertes(semaine)[0]:  # re-vérifié côté serveur
            st.error("Les commandes viennent de fermer, ta modification n'a pas été enregistrée.")
            return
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
        apres_ecriture("Commande enregistrée")

    if c2.button(
        "Reprendre la semaine précédente",
        disabled=any(cmd.values()),
        help="Disponible tant que rien n'est commandé cette semaine.",
    ):
        if not admin and not commandes_ouvertes(semaine)[0]:
            st.error("Les commandes viennent de fermer.")
            return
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
        apres_ecriture("Commande reprise de la semaine précédente")

    if modifie:
        st.caption("Modifications non enregistrées.")


# =====================================================================
# Pages entreprise
# =====================================================================
def page_entreprise(semaine, user):
    st.subheader(f"Commande de {user['nom']}")
    grille_commandes(semaine, user["eid"], user["nom"], admin=False)


# =====================================================================
# Pages admin
# =====================================================================
def limite_par_defaut(semaine):
    return dt.datetime.combine(semaine - dt.timedelta(days=1), dt.time(18, 0))


def changer_publication(semaine):
    """Appelé dès que l'interrupteur change : l'effet est immédiat."""
    cle = f"pub_{semaine}"
    pub = st.session_state[cle]
    if pub and not charger_menus(semaine):
        st.session_state[cle] = False
        flash("Enregistre d'abord au moins un menu avant de publier.", "⚠️")
        return
    ecrire(
        (
            """INSERT INTO semaines (semaine, publiee) VALUES (%s,%s)
               ON CONFLICT (semaine) DO UPDATE SET publiee = EXCLUDED.publiee""",
            [(semaine, pub)],
        )
    )
    flash(
        "Menus publiés : les entreprises peuvent commander."
        if pub
        else "Menus retirés : les entreprises ne les voient plus."
    )


def changer_limite(semaine):
    """Appelé dès que la case, la date ou l'heure change : l'effet est immédiat."""
    if st.session_state.get(f"avec_limite_{semaine}"):
        defaut = limite_par_defaut(semaine)
        jour = st.session_state.get(f"jl_{semaine}", defaut.date())
        heure = st.session_state.get(f"hl_{semaine}", defaut.time())
        limite = dt.datetime.combine(jour, heure)
    else:
        limite = None
    ecrire(
        (
            """INSERT INTO semaines (semaine, publiee, limite) VALUES (%s, FALSE, %s)
               ON CONFLICT (semaine) DO UPDATE SET limite = EXCLUDED.limite""",
            [(semaine, limite)],
        )
    )
    flash("Date limite enregistrée" if limite else "Date limite retirée")


def page_menus(semaine):
    existant = charger_menus(semaine)
    publiee, limite = etat_semaine(semaine)
    v = version()

    # ---- Publication (chaque changement s'applique tout de suite) ----
    with st.container(border=True):
        st.markdown("**Publication aux entreprises**")
        st.toggle(
            "Publier les menus (les entreprises peuvent alors les voir et commander)",
            value=publiee,
            key=f"pub_{semaine}",
            on_change=changer_publication,
            args=(semaine,),
        )
        avec_limite = st.checkbox(
            "Fixer une date limite de commande",
            value=limite is not None,
            key=f"avec_limite_{semaine}",
            on_change=changer_limite,
            args=(semaine,),
        )
        if avec_limite:
            defaut = limite or limite_par_defaut(semaine)
            d1, d2, _ = st.columns([1, 1, 2])
            d1.date_input(
                "Date limite",
                value=defaut.date(),
                key=f"jl_{semaine}",
                on_change=changer_limite,
                args=(semaine,),
            )
            d2.time_input(
                "Heure limite",
                value=defaut.time().replace(second=0, microsecond=0),
                key=f"hl_{semaine}",
                on_change=changer_limite,
                args=(semaine,),
            )
        if publiee:
            st.success("Publié. " + commandes_ouvertes(semaine)[1])
        else:
            st.info("Brouillon : les entreprises ne voient pas encore ces menus.")

    # ---- Menus ----
    st.write("")
    if publiee:
        st.caption("Ces menus sont publiés : les entreprises voient immédiatement tes modifications.")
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
        key=f"menus_{semaine}_{v}",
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

    if modifie and publiee:
        st.warning("Modifications non enregistrées : les entreprises ne les voient pas encore.")
    elif modifie:
        st.caption("Modifications non enregistrées.")


def page_commandes_admin(semaine):
    entreprises = requete("SELECT id, nom FROM entreprises ORDER BY nom")
    if not entreprises:
        st.info("Aucune entreprise pour le moment. Ajoutes-en dans l'onglet Entreprises.")
        return
    noms = {nom: eid for eid, nom in entreprises}
    choix = st.selectbox("Entreprise", list(noms))
    grille_commandes(semaine, noms[choix], choix, admin=True)


def page_dashboard(semaine):
    publiee, limite = etat_semaine(semaine)
    statut = "Menus publiés" if publiee else "Menus non publiés"
    if limite:
        statut += f", commandes jusqu'au {fmt_dt(limite)}"
    st.caption(statut + ".")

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

    attente = [
        nom
        for (nom,) in requete(
            """SELECT e.nom FROM entreprises e
               WHERE NOT EXISTS (
                   SELECT 1 FROM commandes c
                   WHERE c.entreprise_id = e.id AND c.semaine=%s AND c.quantite > 0)
               ORDER BY e.nom""",
            (semaine,),
        )
    ]
    if attente:
        with st.expander(f"{len(attente)} entreprise(s) n'ont pas encore commandé"):
            st.write(", ".join(attente))

    st.write("")
    today = aujourdhui()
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


def page_entreprises():
    entreprises = requete("SELECT id, nom, code FROM entreprises ORDER BY nom")

    with st.form("ajout_entreprise", clear_on_submit=True):
        nom = st.text_input("Nouvelle entreprise")
        if st.form_submit_button("Ajouter l'entreprise") and nom.strip():
            ecrire(
                (
                    "INSERT INTO entreprises (nom, code) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                    [(nom.strip(), nouveau_code())],
                )
            )
            flash(f"{nom.strip()} ajoutée")
            st.rerun()

    if not entreprises:
        st.info("Ajoute ta première entreprise : elle recevra un code d'accès personnel.")
        return

    st.dataframe(
        pd.DataFrame([(n, c) for _, n, c in entreprises], columns=["Entreprise", "Code d'accès"]),
        hide_index=True,
    )

    st.subheader("Gérer une entreprise")
    cible = st.selectbox("Entreprise", [n for _, n, _ in entreprises], index=None, placeholder="Choisir")
    if not cible:
        return
    eid, _, code = next(e for e in entreprises if e[1] == cible)

    st.caption("Message à envoyer à l'entreprise :")
    st.code(
        f"Bonjour, voici votre code d'accès pour commander vos gamelles : {code}",
        language=None,
    )

    c1, c2, _ = st.columns([1.4, 1.4, 3])
    if c1.button("Générer un nouveau code"):
        ecrire(("UPDATE entreprises SET code=%s WHERE id=%s", [(nouveau_code(), eid)]))
        flash(f"Nouveau code créé pour {cible}")
        st.rerun()

    with c2.popover("Supprimer"):
        confirme = st.checkbox(f"Supprimer {cible} et toutes ses commandes")
        if st.button("Confirmer la suppression", disabled=not confirme):
            ecrire(
                ("DELETE FROM commandes WHERE entreprise_id=%s", [(eid,)]),
                ("DELETE FROM entreprises WHERE id=%s", [(eid,)]),
            )
            flash(f"{cible} supprimée")
            st.rerun()


# =====================================================================
# Application
# =====================================================================
PAGES_ADMIN = {
    "🍽️ Menus": page_menus,
    "📝 Commandes": page_commandes_admin,
    "📊 Tableau de bord": page_dashboard,
    "🏢 Entreprises": None,
}

user = connecte()
if user:
    message = st.session_state.pop("_flash", None)
    if message:
        st.toast(message[0], icon=message[1])

    est_admin = user["role"] == "admin"
    titre, nav, quitter = st.columns([1.2, 3, 1.1])
    titre.title("🍱 Gamelles")
    if est_admin:
        page = nav.radio(
            "Navigation",
            list(PAGES_ADMIN),
            index=2,
            horizontal=True,
            label_visibility="collapsed",
            key="page",
        )
    else:
        nav.markdown(f"Connecté : **{escape(user['nom'])}**")
    quitter.button("Se déconnecter", on_click=deconnecter)

    if est_admin and page == "🏢 Entreprises":
        st.divider()
        page_entreprises()
    else:
        semaine = barre_semaine()
        st.divider()
        if est_admin:
            PAGES_ADMIN[page](semaine)
        else:
            page_entreprise(semaine, user)
