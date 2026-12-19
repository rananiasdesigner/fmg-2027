# Arquitetura — Férias Mil Grau

O ZIP contém um aplicativo Flask com páginas Jinja em `templates/`, backend de inscrições e administração em `app.py`, PostgreSQL via `psycopg2` e Gunicorn. A tela pública busca as vagas por `GET /api/quartos`; envios de inscrição e ocupação dependem do banco PostgreSQL configurado por `DATABASE_URL`.

A identidade visual e o fluxo multi-etapas existentes são mantidos. O catálogo tem 24 quartos, 12 por categoria, capacidade de 8 pessoas cada. Quando o banco não está configurado, a API pode servir o catálogo inicial para que o seletor não fique em branco, mas deve marcar claramente o estado não sincronizado; inscrições não são confirmadas sem validação transacional no banco.
