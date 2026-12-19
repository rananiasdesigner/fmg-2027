"""
Férias Mil Grau — Sistema de Inscrição 2027 (Python/Flask + PostgreSQL)
Arquivos de documentos armazenados no banco como BYTEA — sem dependência de disco.
Compatível com Railway, Render, Heroku e qualquer VPS com PostgreSQL.
"""

import os, random, string, csv, io
from datetime import datetime
from functools import wraps
from contextlib import contextmanager

from flask import (Flask, render_template, request, jsonify,
                   redirect, url_for, session, send_from_directory,
                   send_file, abort, Response)
from werkzeug.utils import secure_filename

# ── PDF (opcional) ────────────────────────────────────────────────────────────
try:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.lib.units import cm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.enums import TA_CENTER
    REPORTLAB_OK = True
except ImportError:
    REPORTLAB_OK = False

# ══════════════════════════════════════════════════════════════════════════════
#  BANCO DE DADOS — PostgreSQL via psycopg2
# ══════════════════════════════════════════════════════════════════════════════
import psycopg2
import psycopg2.extras
from psycopg2 import pool as pg_pool

DATABASE_URL = os.environ.get('DATABASE_URL', '')

# Render/Railway/Heroku às vezes entregam "postgres://"
if DATABASE_URL.startswith('postgres://'):
    DATABASE_URL = DATABASE_URL.replace('postgres://', 'postgresql://', 1)

# SSL obrigatório na nuvem
if DATABASE_URL and 'sslmode' not in DATABASE_URL:
    sep = '&' if '?' in DATABASE_URL else '?'
    DATABASE_URL = DATABASE_URL + sep + 'sslmode=require'

_pool = None

def get_pool():
    global _pool
    if _pool is None:
        if not DATABASE_URL:
            raise RuntimeError(
                "DATABASE_URL nao definida. No Render: "
                "copie a Internal Database URL do banco e cole em Environment > DATABASE_URL"
            )
        safe = DATABASE_URL.split('@')[-1] if '@' in DATABASE_URL else '???'
        print(f"Conectando ao PostgreSQL: ...@{safe}")
        _pool = pg_pool.ThreadedConnectionPool(1, 10, DATABASE_URL)
        print("Pool de conexoes criado.")
    return _pool

@contextmanager
def get_db():
    conn = get_pool().getconn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        get_pool().putconn(conn)

def query(sql, params=(), *, fetch='all', conn=None):
    pg_sql = sql.replace('?', '%s')
    def _run(c):
        with c.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(pg_sql, params)
            if fetch == 'all':
                return [dict(r) for r in cur.fetchall()]
            elif fetch == 'one':
                row = cur.fetchone()
                return dict(row) if row else None
            elif fetch == 'scalar':
                row = cur.fetchone()
                return list(row.values())[0] if row else None
            return None
    if conn:
        return _run(conn)
    with get_db() as c:
        return _run(c)

def execute(sql, params=(), *, conn=None):
    pg_sql = sql.replace('?', '%s')
    if conn:
        with conn.cursor() as cur:
            cur.execute(pg_sql, params)
        return
    with get_db() as c:
        with c.cursor() as cur:
            cur.execute(pg_sql, params)

def init_db():
    """Cria/atualiza as tabelas. Roda automaticamente ao iniciar."""
    with get_db() as conn:
        with conn.cursor() as cur:

            # Tabela principal
            cur.execute("""
                CREATE TABLE IF NOT EXISTS participantes (
                    id          TEXT PRIMARY KEY,
                    nome        TEXT NOT NULL,
                    email       TEXT NOT NULL,
                    telefone    TEXT NOT NULL,
                    idade       TEXT DEFAULT '',
                    cidade      TEXT DEFAULT '',
                    quarto_id   TEXT DEFAULT '',
                    quarto_nome TEXT DEFAULT '',
                    dias        TEXT DEFAULT '',
                    checkin     TEXT DEFAULT 'Nao',
                    status      TEXT DEFAULT 'Confirmado',
                    data        TEXT DEFAULT ''
                )
            """)

            # Tabela de documentos — arquivos em BYTEA (sem disco)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS documentos (
                    id                      SERIAL PRIMARY KEY,
                    ticket_id               TEXT NOT NULL UNIQUE
                                            REFERENCES participantes(id) ON DELETE CASCADE,
                    doc_participante_nome   TEXT DEFAULT '',
                    doc_participante_mime   TEXT DEFAULT '',
                    doc_participante_dados  BYTEA,
                    doc_responsavel_nome    TEXT DEFAULT '',
                    doc_responsavel_mime    TEXT DEFAULT '',
                    doc_responsavel_dados   BYTEA,
                    autorizacao_nome        TEXT DEFAULT '',
                    autorizacao_mime        TEXT DEFAULT '',
                    autorizacao_dados       BYTEA,
                    atestado_nome           TEXT DEFAULT '',
                    atestado_mime           TEXT DEFAULT '',
                    atestado_dados          BYTEA,
                    comunicacao_nome        TEXT DEFAULT '',
                    comunicacao_mime        TEXT DEFAULT '',
                    comunicacao_dados       BYTEA
                )
            """)

            # Migracao: adiciona colunas novas em bancos antigos (ADD COLUMN IF NOT EXISTS)
            colunas_migrar = [
                ('doc_participante_nome',  "TEXT DEFAULT ''"),
                ('doc_participante_mime',  "TEXT DEFAULT ''"),
                ('doc_participante_dados', "BYTEA"),
                ('doc_responsavel_nome',   "TEXT DEFAULT ''"),
                ('doc_responsavel_mime',   "TEXT DEFAULT ''"),
                ('doc_responsavel_dados',  "BYTEA"),
                ('autorizacao_nome',       "TEXT DEFAULT ''"),
                ('autorizacao_mime',       "TEXT DEFAULT ''"),
                ('autorizacao_dados',      "BYTEA"),
                ('atestado_nome',          "TEXT DEFAULT ''"),
                ('atestado_mime',          "TEXT DEFAULT ''"),
                ('atestado_dados',         "BYTEA"),
                ('comunicacao_nome',       "TEXT DEFAULT ''"),
                ('comunicacao_mime',       "TEXT DEFAULT ''"),
                ('comunicacao_dados',      "BYTEA"),
            ]
            for col, tipo in colunas_migrar:
                cur.execute(
                    "ALTER TABLE documentos ADD COLUMN IF NOT EXISTS " + col + " " + tipo
                )

            # Pagamento parcelado (bancos criados antes desta versão)
            for col, tipo in [('parcelas', 'INTEGER DEFAULT 1'),
                              ('parcelas_pagas', 'INTEGER DEFAULT 0'),
                              ('valor_total', 'INTEGER DEFAULT 0')]:
                cur.execute("ALTER TABLE participantes ADD COLUMN IF NOT EXISTS " + col + " " + tipo)

            # Galeria de fotos dos eventos (imagens em BYTEA, como os documentos)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS galeria_fotos (
                    id        SERIAL PRIMARY KEY,
                    evento    TEXT NOT NULL,
                    legenda   TEXT DEFAULT '',
                    mime      TEXT NOT NULL,
                    dados     BYTEA NOT NULL,
                    criado_em TIMESTAMP DEFAULT NOW()
                )
            """)

    print("Banco PostgreSQL inicializado com sucesso.")


# ══════════════════════════════════════════════════════════════════════════════
#  QUARTOS
# ══════════════════════════════════════════════════════════════════════════════
# ── Configuração do evento (edite aqui nome e datas) ──────────────────────────
EVENTO = {'nome': 'Férias Mil Grau', 'ano': 2027}
DIAS_EVENTO = {          # chave curta -> rótulo exibido
    'sex': 'Sexta 30/07',
    'sab': 'Sábado 31/07',
    'dom': 'Domingo 01/08',
}

# Pagamento: valor total da inscrição e máximo de parcelas (6x de R$ 50 = R$ 300)
PAGAMENTO = {'total': 300, 'max_parcelas': 6}

def parcelas_valida(valor, padrao=1):
    """Converte para int e garante que está entre 1 e o máximo permitido."""
    try:
        n = int(valor)
    except (TypeError, ValueError):
        return padrao
    return n if 1 <= n <= PAGAMENTO['max_parcelas'] else padrao

QUARTOS_CAPACIDADE = 8
QUARTOS_POR_GENERO = 12

def build_quartos():
    quartos = []
    for n in range(1, QUARTOS_POR_GENERO * 2 + 1):
        if n <= 4:    genero, grupo, cor = 'Meninas', 'Laranja', 'laranja'
        elif n <= 8:  genero, grupo, cor = 'Meninas', 'Roxo',    'roxo'
        elif n <= 12: genero, grupo, cor = 'Meninas', 'Verde',   'verde'
        elif n <= 16: genero, grupo, cor = 'Meninos', 'Laranja', 'laranja'
        elif n <= 20: genero, grupo, cor = 'Meninos', 'Roxo',    'roxo'
        else:         genero, grupo, cor = 'Meninos', 'Verde',   'verde'
        quartos.append(dict(
            id=f"Q{n:02d}", num=n, genero=genero,
            grupo=grupo, cor=cor, capacidade=QUARTOS_CAPACIDADE
        ))
    return quartos

def get_quartos_com_vagas(conn=None):
    quartos = build_quartos()
    sincronizado = bool(DATABASE_URL)
    if sincronizado:
        try:
            rows = query(
                "SELECT quarto_id, COUNT(*) as total FROM participantes "
                "WHERE status != 'Cancelado' AND quarto_id IS NOT NULL AND quarto_id != '' "
                "GROUP BY quarto_id",
                fetch='all', conn=conn
            )
        except Exception as e:
            print(f"AVISO: ocupacao de quartos indisponivel: {e}")
            rows = []
            sincronizado = False
    else:
        rows = []
    ocupados = {r['quarto_id']: int(r['total']) for r in rows}
    for q in quartos:
        q['ocupados'] = ocupados.get(q['id'], 0)
        q['vagas']    = max(0, q['capacidade'] - q['ocupados'])
        q['sincronizado'] = sincronizado
    return quartos

# ══════════════════════════════════════════════════════════════════════════════
#  HELPERS
# ══════════════════════════════════════════════════════════════════════════════
ALLOWED_EXT = {'pdf', 'jpg', 'jpeg', 'png', 'doc', 'docx'}
MIME_MAP = {
    'pdf': 'application/pdf', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg',
    'png': 'image/png', 'doc': 'application/msword',
    'docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
}

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXT

def gen_id(conn=None):
    chars = string.ascii_uppercase + string.digits
    for _ in range(20):
        tid = 'FMG-' + ''.join(random.choices(chars, k=6))
        if not query("SELECT id FROM participantes WHERE id=?", (tid,), fetch='one', conn=conn):
            return tid
    raise RuntimeError("Nao foi possivel gerar ID unico.")

def format_br(dt: datetime):
    return dt.strftime('%d/%m/%Y %H:%M')

# ══════════════════════════════════════════════════════════════════════════════
#  FLASK APP
# ══════════════════════════════════════════════════════════════════════════════
app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'fmg-secret-mude-em-producao-2026')
app.config['MAX_CONTENT_LENGTH'] = 12 * 1024 * 1024  # 12 MB por requisição (fotos: 8 MB cada, enviadas uma a uma)

ADMIN_USER = os.environ.get('ADMIN_USER', 'admin')
ADMIN_PASS = os.environ.get('ADMIN_PASS', 'admin123')


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get('admin_logged'):
            return redirect(url_for('admin_login'))
        return f(*args, **kwargs)
    return decorated

# ══════════════════════════════════════════════════════════════════════════════
#  ROTAS — INSCRIÇÃO PÚBLICA
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/')
def index():
    return render_template('inscricao.html', evento=EVENTO, dias=list(DIAS_EVENTO.items()), pagamento=PAGAMENTO)

# ══════════════════════════════════════════════════════════════════════════════
#  GALERIA DE FOTOS
# ══════════════════════════════════════════════════════════════════════════════
FOTO_MIME = {'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'png': 'image/png', 'webp': 'image/webp'}
FOTO_MAX = 8 * 1024 * 1024

def _fotos_agrupadas():
    """Lista [(evento, [fotos])] com os eventos mais recentes primeiro."""
    rows = query("SELECT id, evento, legenda FROM galeria_fotos ORDER BY evento DESC, id DESC")
    grupos = {}
    for r in rows:
        grupos.setdefault(r['evento'], []).append(r)
    return list(grupos.items())

@app.route('/galeria')
def galeria():
    try:
        grupos = _fotos_agrupadas()
    except Exception as e:
        print(f"ERRO galeria: {e}")
        grupos = []
    # Fotos fixas do projeto (static/galeria/*) — aparecem primeiro, no carrossel e na grade
    pasta = os.path.join(app.static_folder, 'galeria')
    fixas = []
    if os.path.isdir(pasta):
        for nome in sorted(os.listdir(pasta)):
            if nome.rsplit('.', 1)[-1].lower() in FOTO_MIME:
                fixas.append({'src': url_for('static', filename='galeria/' + nome), 'legenda': ''})
    grupos = [(n, [{'src': f"/galeria/foto/{f['id']}", 'legenda': f['legenda']} for f in fs]) for n, fs in grupos]
    if fixas:
        grupos.insert(0, ('Últimos eventos', fixas))
    todas = [f for _, fs in grupos for f in fs]
    return render_template('galeria.html', evento=EVENTO, grupos=grupos, todas=todas)

@app.route('/galeria/foto/<int:foto_id>')
def galeria_foto(foto_id):
    row = query("SELECT mime, dados FROM galeria_fotos WHERE id=?", (foto_id,), fetch='one')
    if not row:
        abort(404)
    dados = bytes(row['dados'])
    return Response(dados, mimetype=row['mime'],
                    headers={'Cache-Control': 'public, max-age=86400', 'Content-Length': str(len(dados))})

@app.route('/admin/galeria')
@login_required
def admin_galeria():
    return render_template('admin_galeria.html', grupos=_fotos_agrupadas())

@app.route('/api/admin/galeria', methods=['POST'])
@login_required
def api_admin_galeria_upload():
    evento = request.form.get('evento', '').strip()[:80]
    legenda = request.form.get('legenda', '').strip()[:120]
    f = request.files.get('foto')
    if not evento or not f or not f.filename:
        return jsonify(error='Informe o evento e escolha uma foto.'), 400
    ext = f.filename.rsplit('.', 1)[-1].lower() if '.' in f.filename else ''
    if ext not in FOTO_MIME:
        return jsonify(error='Formato não permitido (use JPG, PNG ou WebP).'), 400
    dados = f.read()
    if len(dados) > FOTO_MAX:
        return jsonify(error='Foto maior que 8 MB.'), 400
    execute("INSERT INTO galeria_fotos (evento, legenda, mime, dados) VALUES (?,?,?,?)",
            (evento, legenda, FOTO_MIME[ext], psycopg2.Binary(dados)))
    return jsonify(ok=True), 201

@app.route('/api/admin/galeria/<int:foto_id>', methods=['DELETE'])
@login_required
def api_admin_galeria_excluir(foto_id):
    execute("DELETE FROM galeria_fotos WHERE id=?", (foto_id,))
    return jsonify(ok=True)


@app.route('/api/quartos')
def api_quartos():
    return jsonify(get_quartos_com_vagas())

@app.route('/api/inscricao', methods=['POST'])
def api_inscricao():
    data     = request.get_json(force=True)
    nome     = (data.get('nome') or '').strip()
    email    = (data.get('email') or '').strip()
    telefone = (data.get('telefone') or '').strip()
    if not nome or not email or not telefone:
        return jsonify(error='Campos obrigatórios ausentes'), 400

    quarto_id = (data.get('quarto_id') or '').strip()
    if not DATABASE_URL:
        return jsonify(error='A reserva está indisponível porque o banco de dados não está configurado.'), 503

    dias  = data.get('dias', ', '.join(DIAS_EVENTO.values()))
    now   = format_br(datetime.now())

    try:
        with get_db() as conn:
            # Serializa tentativas simultâneas no mesmo quarto antes de verificar as vagas.
            execute("SELECT pg_advisory_xact_lock(hashtext(?))", (quarto_id,), conn=conn)
            quartos = get_quartos_com_vagas(conn=conn)
            if not quartos or not quartos[0]['sincronizado']:
                return jsonify(error='Não foi possível confirmar as vagas agora. Tente novamente.'), 503
            q_info = next((q for q in quartos if q['id'] == quarto_id), None)
            if not q_info:
                return jsonify(error='Quarto inválido'), 400
            if q_info['vagas'] <= 0:
                return jsonify(error='Quarto sem vagas disponíveis'), 409

            tid   = gen_id(conn=conn)
            qNome = f"Quarto {q_info['num']} — {q_info['genero']} {q_info['grupo']}"
            execute(
                "INSERT INTO participantes (id,nome,email,telefone,idade,cidade,"
                "quarto_id,quarto_nome,dias,checkin,status,data,parcelas,valor_total) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (tid, nome, email, telefone,
                 data.get('idade',''), data.get('cidade',''),
                 quarto_id, qNome, dias, 'Não', 'Confirmado', now,
                 parcelas_valida(data.get('parcelas'), PAGAMENTO['max_parcelas']), PAGAMENTO['total']),
                conn=conn
            )
            execute("INSERT INTO documentos (ticket_id) VALUES (?)", (tid,), conn=conn)
    except Exception:
        app.logger.exception('Falha ao confirmar inscrição ou verificar a disponibilidade do quarto')
        return jsonify(error='Não foi possível confirmar a vaga agora. Tente novamente mais tarde.'), 503

    return jsonify(id=tid, quarto_nome=qNome), 201

@app.route('/api/anexo/upload', methods=['POST'])
def api_upload():
    """Recebe o arquivo e salva como BYTEA no PostgreSQL — sem uso de disco."""
    ticket_id = request.form.get('ticket_id', '').strip()
    tipo      = request.form.get('tipo', '').strip()
    TIPOS_VALIDOS = ('doc_participante','doc_responsavel','autorizacao','atestado','comunicacao')
    if not ticket_id or tipo not in TIPOS_VALIDOS:
        return jsonify(error='Parametros invalidos'), 400

    f = request.files.get('arquivo')
    if not f or not allowed_file(f.filename):
        return jsonify(error='Arquivo invalido ou formato nao permitido'), 400

    ext      = f.filename.rsplit('.', 1)[1].lower()
    nome_arq = secure_filename(f"{ticket_id}_{tipo}.{ext}")
    mime     = MIME_MAP.get(ext, 'application/octet-stream')
    dados    = f.read()  # bytes -> BYTEA
    if len(dados) > 10 * 1024 * 1024:
        return jsonify(error='Arquivo maior que 10 MB'), 400

    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                # Garante que a linha existe (INSERT OR IGNORE equivalente)
                cur.execute(
                    "INSERT INTO documentos (ticket_id) VALUES (%s) "
                    "ON CONFLICT (ticket_id) DO NOTHING",
                    (ticket_id,)
                )
                # Atualiza as 3 colunas do tipo enviado
                col_nome  = tipo + "_nome"
                col_mime  = tipo + "_mime"
                col_dados = tipo + "_dados"
                cur.execute(
                    f"UPDATE documentos SET {col_nome} = %s, {col_mime} = %s, {col_dados} = %s "
                    f"WHERE ticket_id = %s",
                    (nome_arq, mime, psycopg2.Binary(dados), ticket_id)
                )
                rows_updated = cur.rowcount
                print(f"Upload {tipo} para {ticket_id}: {rows_updated} linha(s) atualizada(s), {len(dados)} bytes")

    except Exception as e:
        print(f"ERRO no upload {tipo} para {ticket_id}: {e}")
        return jsonify(error=f'Erro ao salvar documento: {str(e)}'), 500

    return jsonify(ok=True, filename=nome_arq)


@app.route('/admin/arquivo/<ticket_id>/<tipo>')
@login_required
def baixar_arquivo(ticket_id, tipo):
    """Serve o arquivo do banco diretamente para o admin — sem disco."""
    TIPOS_VALIDOS = ('doc_participante','doc_responsavel','autorizacao','atestado','comunicacao')
    if tipo not in TIPOS_VALIDOS:
        abort(400)

    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT {tipo}_nome, {tipo}_mime, {tipo}_dados "
                f"FROM documentos WHERE ticket_id = %s",
                (ticket_id,)
            )
            row = cur.fetchone()

    if not row or not row[2]:  # sem dados
        abort(404)

    nome_arq, mime, dados = row
    # dados pode ser memoryview (psycopg2) — converter para bytes
    if isinstance(dados, memoryview):
        dados = bytes(dados)

    return Response(
        dados,
        mimetype=mime or 'application/octet-stream',
        headers={
            'Content-Disposition': f'inline; filename="{nome_arq}"',
            'Content-Length': str(len(dados)),
        }
    )

@app.route('/api/pdf/<ticket_id>')
def api_pdf(ticket_id):
    if not REPORTLAB_OK:
        return jsonify(error='ReportLab não instalado.'), 501
    p = query("SELECT * FROM participantes WHERE id=?", (ticket_id,), fetch='one')
    if not p:
        abort(404)
    buf = io.BytesIO()
    _gerar_pdf(p, buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True,
                     download_name=f"inscricao_{ticket_id}.pdf",
                     mimetype='application/pdf')

def _brl(v):
    return 'R$ ' + (f"{v:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.') if v % 1 else f"{int(v):,}".replace(',', '.'))

def _txt_pagamento(p):
    n = int(p.get('parcelas') or 1); total = int(p.get('valor_total') or PAGAMENTO['total'])
    plano = 'À vista' if n == 1 else f"{n}x de {_brl(total / n)}"
    return f"{plano} (total {_brl(total)}) | pagas: {int(p.get('parcelas_pagas') or 0)} de {n}"

def _gerar_pdf(p, dest):
    doc  = SimpleDocTemplate(dest, pagesize=A4,
                             leftMargin=2*cm, rightMargin=2*cm,
                             topMargin=2*cm, bottomMargin=2*cm)
    title_style = ParagraphStyle('title', fontSize=28, fontName='Helvetica-Bold',
                                 alignment=TA_CENTER, textColor=colors.HexColor('#0066CC'))
    sub_style   = ParagraphStyle('sub', fontSize=12, fontName='Helvetica',
                                 alignment=TA_CENTER, textColor=colors.HexColor('#7AADCC'),
                                 spaceAfter=20)
    elems = [
        Paragraph(f"FÉRIAS MIL GRAU {EVENTO['ano']}", title_style),
        Paragraph("Comprovante de Inscrição", sub_style),
        Spacer(1, 0.5*cm),
    ]
    data = [
        ['Campo', 'Informação'],
        ['Código', p['id']], ['Nome', p['nome']],
        ['E-mail', p['email']], ['Telefone', p['telefone']],
        ['Idade', p.get('idade') or '—'], ['Cidade', p.get('cidade') or '—'],
        ['Quarto', p.get('quarto_nome') or '—'], ['Dias', p.get('dias') or '—'],
        ['Pagamento', _txt_pagamento(p)],
        ['Status', p.get('status') or 'Confirmado'],
        ['Data de inscrição', p.get('data') or '—'],
    ]
    t = Table(data, colWidths=[5*cm, 11*cm], rowHeights=0.8*cm)
    t.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,0), colors.HexColor('#0066CC')),
        ('TEXTCOLOR',  (0,0), (-1,0), colors.white),
        ('FONTNAME',   (0,0), (-1,0), 'Helvetica-Bold'),
        ('FONTSIZE',   (0,0), (-1,0), 11),
        ('ROWBACKGROUNDS', (0,1), (-1,-1),
         [colors.HexColor('#0D1B2A'), colors.HexColor('#0A0F1E')]),
        ('TEXTCOLOR',  (0,1), (-1,-1), colors.HexColor('#F0F8FF')),
        ('FONTNAME',   (0,1), (0,-1), 'Helvetica-Bold'),
        ('FONTSIZE',   (0,1), (-1,-1), 10),
        ('GRID',       (0,0), (-1,-1), 0.5, colors.HexColor('#1A3A5C')),
        ('VALIGN',     (0,0), (-1,-1), 'MIDDLE'),
    ]))
    elems.append(t)
    elems.append(Spacer(1, 1*cm))
    elems.append(Paragraph(
        "<i>Apresente este comprovante (ou o QR Code) no check-in do evento.</i>",
        ParagraphStyle('note', fontSize=9, textColor=colors.grey, alignment=TA_CENTER)
    ))
    doc.build(elems)

# ══════════════════════════════════════════════════════════════════════════════
#  ROTAS — ADMIN
# ══════════════════════════════════════════════════════════════════════════════

@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    error = None
    if request.method == 'POST':
        if (request.form.get('usuario') == ADMIN_USER and
                request.form.get('senha') == ADMIN_PASS):
            session['admin_logged'] = True
            return redirect(url_for('admin_dashboard'))
        error = 'Usuário ou senha incorretos.'
    return render_template('admin_login.html', error=error)

@app.route('/admin/logout')
def admin_logout():
    session.clear()
    return redirect(url_for('admin_login'))

@app.route('/admin')
@login_required
def admin_dashboard():
    return render_template('admin.html', pagamento=PAGAMENTO)

@app.route('/api/admin/stats')
@login_required
def api_admin_stats():
    total    = query("SELECT COUNT(*) FROM participantes WHERE status!='Cancelado'", fetch='scalar')
    checkin  = query("SELECT COUNT(*) FROM participantes WHERE checkin='Sim'", fetch='scalar')
    com_docs = query(
        "SELECT COUNT(DISTINCT p.id) FROM participantes p "
        "JOIN documentos d ON p.id = d.ticket_id WHERE p.status != 'Cancelado'",
        fetch='scalar'
    )
    quartos  = get_quartos_com_vagas()
    return jsonify(
        total=total, checkin=checkin, com_docs=com_docs,
        ocupados=sum(q['ocupados'] for q in quartos),
        lotados=sum(1 for q in quartos if q['vagas'] <= 0),
        quartos=quartos
    )

@app.route('/api/admin/participantes')
@login_required
def api_admin_participantes():
    q      = request.args.get('q', '').lower()
    status = request.args.get('status', '')

    sql = """
        SELECT p.*,
               d.doc_participante_nome, d.doc_responsavel_nome,
               d.autorizacao_nome,      d.atestado_nome,
               d.comunicacao_nome
        FROM participantes p
        LEFT JOIN documentos d ON p.id = d.ticket_id
        WHERE 1=1
    """
    params = []
    if q:
        sql += " AND (LOWER(p.nome) LIKE %s OR LOWER(p.email) LIKE %s OR LOWER(p.id) LIKE %s OR LOWER(p.quarto_nome) LIKE %s)"
        params += [f'%{q}%'] * 4
    if status == 'checkin':
        sql += " AND p.checkin='Sim'"
    elif status:
        sql += " AND p.status=%s"
        params.append(status)
    sql += " ORDER BY p.data DESC"

    with get_db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            rows = [dict(r) for r in cur.fetchall()]

    result = []
    for r in rows:
        # monta dict de docs: True se tem arquivo, False se não
        r['docs'] = {
            'doc_participante': bool(r.pop('doc_participante_nome', '')),
            'doc_responsavel':  bool(r.pop('doc_responsavel_nome', '')),
            'autorizacao':      bool(r.pop('autorizacao_nome', '')),
            'atestado':         bool(r.pop('atestado_nome', '')),
            'comunicacao':      bool(r.pop('comunicacao_nome', '')),
        }
        result.append(r)
    return jsonify(result)

@app.route('/api/admin/participante', methods=['POST'])
@login_required
def api_admin_novo():
    data      = request.get_json(force=True)
    nome      = (data.get('nome') or '').strip()
    email     = (data.get('email') or '').strip()
    telefone  = (data.get('telefone') or '').strip()
    quarto_id = data.get('quarto_id', '').strip()
    if not nome or not email or not telefone or not quarto_id:
        return jsonify(error='Campos obrigatórios ausentes'), 400

    quartos = get_quartos_com_vagas()
    q_info  = next((q for q in quartos if q['id'] == quarto_id), None)
    if not q_info:
        return jsonify(error='Quarto inválido'), 400

    DIAS = DIAS_EVENTO
    dias_str = ', '.join(DIAS[d] for d in data.get('dias', []) if d in DIAS) or '—'
    qNome    = f"Quarto {q_info['num']} — {q_info['genero']} {q_info['grupo']}"
    tid      = gen_id()
    now      = format_br(datetime.now())

    with get_db() as conn:
        execute(
            "INSERT INTO participantes (id,nome,email,telefone,idade,cidade,"
            "quarto_id,quarto_nome,dias,checkin,status,data,parcelas,valor_total) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (tid, nome, email, telefone,
             data.get('idade',''), data.get('cidade',''),
             quarto_id, qNome, dias_str, 'Não', 'Confirmado', now,
             parcelas_valida(data.get('parcelas'), PAGAMENTO['max_parcelas']), PAGAMENTO['total']),
            conn=conn
        )
        execute("INSERT INTO documentos (ticket_id) VALUES (?)", (tid,), conn=conn)

    return jsonify(id=tid, quarto_nome=qNome), 201

@app.route('/api/admin/participante/<tid>', methods=['PUT'])
@login_required
def api_admin_editar(tid):
    data      = request.get_json(force=True)
    n_parc    = parcelas_valida(data.get('parcelas'), 1)
    quarto_id = data.get('quarto_id', '').strip()
    quartos   = get_quartos_com_vagas()
    q_info    = next((q for q in quartos if q['id'] == quarto_id), None)
    qNome     = f"Quarto {q_info['num']} — {q_info['genero']} {q_info['grupo']}" if q_info else '—'
    DIAS = DIAS_EVENTO
    dias_str  = ', '.join(DIAS[d] for d in data.get('dias', []) if d in DIAS) or data.get('dias_str', '—')
    execute(
        "UPDATE participantes SET nome=?,email=?,telefone=?,idade=?,cidade=?,"
        "quarto_id=?,quarto_nome=?,dias=?,status=?,parcelas=?,parcelas_pagas=? WHERE id=?",
        (data.get('nome',''), data.get('email',''), data.get('telefone',''),
         data.get('idade',''), data.get('cidade',''),
         quarto_id, qNome, dias_str, data.get('status','Confirmado'),
         n_parc, min(max(int(data.get('parcelas_pagas') or 0), 0), n_parc), tid)
    )
    return jsonify(ok=True)

@app.route('/api/admin/participante/<tid>/parcela', methods=['POST'])
@login_required
def api_admin_parcela(tid):
    """Soma (+1) ou desfaz (-1) o pagamento de uma parcela."""
    delta = 1 if (request.get_json(force=True).get('delta', 1) or 1) > 0 else -1
    p = query("SELECT parcelas, parcelas_pagas FROM participantes WHERE id=?", (tid,), fetch='one')
    if not p:
        return jsonify(error='not_found'), 404
    novo = min(max((p['parcelas_pagas'] or 0) + delta, 0), p['parcelas'] or 1)
    execute("UPDATE participantes SET parcelas_pagas=? WHERE id=?", (novo, tid))
    return jsonify(ok=True, parcelas_pagas=novo, parcelas=p['parcelas'])

@app.route('/api/admin/participante/<tid>/cancelar', methods=['POST'])
@login_required
def api_admin_cancelar(tid):
    execute("UPDATE participantes SET status='Cancelado' WHERE id=?", (tid,))
    return jsonify(ok=True)

@app.route('/api/admin/participante/<tid>', methods=['DELETE'])
@login_required
def api_admin_excluir(tid):
    execute("DELETE FROM participantes WHERE id=?", (tid,))
    return jsonify(ok=True)

@app.route('/api/admin/checkin', methods=['POST'])
@login_required
def api_admin_checkin():
    tid = (request.get_json(force=True).get('id') or '').strip().upper()
    p   = query("SELECT * FROM participantes WHERE id=?", (tid,), fetch='one')
    if not p:
        return jsonify(error='not_found'), 404
    if p['checkin'] == 'Sim':
        return jsonify(error='already_checked', nome=p['nome']), 409
    if p['status'] == 'Cancelado':
        return jsonify(error='cancelled'), 410
    execute("UPDATE participantes SET checkin='Sim' WHERE id=?", (tid,))
    return jsonify(ok=True, nome=p['nome'], quarto_nome=p['quarto_nome'])

@app.route('/api/admin/exportar-csv')
@login_required
def api_exportar_csv():
    rows = query(
        "SELECT p.*, "
        "  d.doc_participante_nome, d.doc_responsavel_nome, "
        "  d.autorizacao_nome, d.atestado_nome, d.comunicacao_nome "
        "FROM participantes p LEFT JOIN documentos d ON p.id=d.ticket_id ORDER BY p.data DESC",
        fetch='all'
    )
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['ID','Nome','Email','Telefone','Idade','Cidade',
                     'Quarto','Dias','Check-in','Status','Data',
                     'Doc.Participante','Doc.Responsável','Autorização','Atestado','Comunicação',
                     'Parcelas','Parcelas pagas','Valor total'])
    for r in rows:
        writer.writerow([
            r['id'], r['nome'], r['email'], r['telefone'],
            r.get('idade',''), r.get('cidade',''),
            r.get('quarto_nome',''), r.get('dias',''),
            r.get('checkin',''), r.get('status',''), r.get('data',''),
            '✓' if r.get('doc_participante_nome') else '',
            '✓' if r.get('doc_responsavel_nome') else '',
            '✓' if r.get('autorizacao_nome') else '',
            '✓' if r.get('atestado_nome') else '',
            '✓' if r.get('comunicacao_nome') else '',
            r.get('parcelas') or 1, r.get('parcelas_pagas') or 0, r.get('valor_total') or 0,
        ])
    output.seek(0)
    return Response(
        output.getvalue(),
        mimetype='text/csv',
        headers={'Content-Disposition': 'attachment; filename=inscritos_fmg.csv'}
    )

@app.route('/health')
def health():
    try:
        query("SELECT 1", fetch='scalar')
        return jsonify(status='ok', db='postgresql'), 200
    except Exception as e:
        return jsonify(status='error', detail=str(e)), 503

@app.route('/health/live')
def live_health():
    return jsonify(status='ok'), 200

# ══════════════════════════════════════════════════════════════════════════════
#  STARTUP — roda tanto com gunicorn quanto com python app.py
# ══════════════════════════════════════════════════════════════════════════════
with app.app_context():
    try:
        init_db()
    except Exception as e:
        print(f"AVISO init_db: {e}")

if __name__ == '__main__':
    port  = int(os.environ.get('PORT', 5000))
    debug = os.environ.get('FLASK_ENV', 'production') == 'development'
    print(f"Ferias Mil Grau 2027 — http://localhost:{port}")
    print(f"Admin: http://localhost:{port}/admin  |  {ADMIN_USER} / {ADMIN_PASS}")
    app.run(host='0.0.0.0', port=port, debug=debug)
