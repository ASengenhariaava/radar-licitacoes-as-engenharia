name: Radar Diário de Licitações PNCP

on:
  schedule:
    # Disparo da manhã: 06h30 (Horário de Brasília / UTC-3)
    - cron: '30 09 * * *'
    # Disparo da tarde: 17h00 (Horário de Brasília / UTC-3)
    - cron: '00 20 * * *'
  workflow_dispatch:

permissions:
  contents: write

jobs:
  buscar-editais:
    runs-on: ubuntu-latest

    steps:
      - name: Baixar código do repositório
        uses: actions/checkout@v4

      - name: Configurar Python 3.11
        uses: actions/setup-python@v5
        with:
          python-version: '3.11'

      - name: Instalar dependências
        run: |
          python -m pip install --upgrade pip
          pip install requests pymupdf

      - name: Executar varredura nacional no PNCP
        env:
          SMTP_SERVER: ${{ secrets.SMTP_SERVER }}
          SMTP_PORT: ${{ secrets.SMTP_PORT }}
          EMAIL_REMETENTE: ${{ secrets.EMAIL_REMETENTE }}
          EMAIL_SENHA: ${{ secrets.EMAIL_SENHA }}
          EMAIL_DESTINO: ${{ secrets.EMAIL_DESTINO }}
        run: python radar_pncp.py

      - name: Salvar histórico de editais já enviados
        run: |
          git config --local user.email "action@github.com"
          git config --local user.name "GitHub Action"
          git add -A
          git diff --quiet && git diff --staged --quiet || (git commit -m "Atualiza histórico de editais" && git push)
