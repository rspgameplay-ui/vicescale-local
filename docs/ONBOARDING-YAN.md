# Yan: como entrar no projeto ViceScale

Duas coisas, independentes: **(A) usar o painel** (obrigatório, 10 min) e **(B) desenvolver com o
Claude Pro** (opcional, só se for mexer no código). Os detalhes de segurança estão em
[ACESSO-REMOTO.md](ACESSO-REMOTO.md).

O ViceScale roda no PC do Renan (`desktop-bss4b0t`, IP Tailscale `100.112.91.23`). O seu notebook não
processa nada: ele só precisa do Tailscale e do navegador.

---

## A. Usar o painel (todo dia)

1. **Crie sua conta no Tailscale** (grátis, https://login.tailscale.com) com o seu e-mail. Use o mesmo e-mail
   que o Renan convidou.
2. **Instale o Tailscale** no seu Windows: https://tailscale.com/download/windows. Entre com a conta e deixe
   em *Connected* (ícone na bandeja).
3. **Aceite o convite** do PC do Renan (e-mail do Tailscale, ou *Machines → Shared with you*).
4. Abra no navegador: **http://100.112.91.23:3000**
   - Salve nos favoritos. No Chrome/Edge: menu → *Salvar e compartilhar → Instalar página como app*.
5. Se não abrir:
   - O Tailscale está *Connected*? Desligar e ligar de novo resolve a maioria.
   - O PC do Renan está ligado e com o ViceScale no ar? Peça para ele abrir o atalho **ViceScale**.

**Regras de uso**
- O painel não tem senha própria: tudo que você fizer vale para o projeto de verdade (agendar, apagar, publicar).
- Evite subir vários jobs pesados ao mesmo tempo com o Renan: a fila é única (uma GPU).
- **Pacote da semana** e **Baixar para o PC** gravam no PC do Renan, não no seu. Para ter o vídeo, baixe o MP4
  pelo Editor, ou peça a ele.
- Conectar contas do YouTube/TikTok é com o Renan (a sessão do navegador mora no PC dele).

---

## B. Desenvolver com o Claude Pro (opcional)

O plano Claude Pro inclui o **Claude Code**. Você não precisa do mesmo PC nem do mesmo Drive do Renan.

### 1. Ferramentas
Git, Node.js 18+, Python 3.11+ e o Claude Code (https://claude.com/claude-code, ou o app desktop do Claude →
aba *Code*). Entre com a **sua** conta Claude (Pro): cada um usa o próprio limite.

### 2. Acesso ao código
1. Passe ao Renan o seu **usuário do GitHub**. Ele te adiciona como *Collaborator* em
   `rspgameplay-ui/vicescale-local` (repositório privado) e você aceita o convite por e-mail.
2. Clone **fora do Google Drive** (o Drive corrompe `node_modules`):
   ```powershell
   git clone https://github.com/rspgameplay-ui/vicescale-local.git C:\dev\vicescale
   cd C:\dev\vicescale
   ```
3. Trabalhe em branch e abra Pull Request. Não faça push direto na `main`:
   ```powershell
   git checkout -b yan/minha-mudanca
   # ... edite, teste ...
   git push -u origin yan/minha-mudanca
   ```

### 3. Claude Code no projeto
Abra o Claude Code dentro da pasta clonada. Ele lê o [`CLAUDE.md`](../CLAUDE.md) sozinho. Comece pedindo:
> "Leia o README.md inteiro e o CLAUDE.md, depois me resuma a arquitetura e as pendências."

As regras do `CLAUDE.md` valem para você também: nada de API paga, nada de processamento pesado em Edge Function,
nada de placeholder/mock.

### 4. Rodar o painel para testar (só a interface)
```powershell
cd apps\web
copy .env.local.example .env.local
npm install
npm run dev          # http://localhost:3000
```
- O `.env.local.example` já traz a URL e a chave **pública** (anon) do Supabase, que são seguras.
- O worker, a fila e a GPU só existem no PC do Renan. No seu `npm run dev`, as telas que chamam o worker
  (upload, ViceScrap) mostram "Media Worker offline". Para testar fluxos completos, use o painel do Renan
  (parte A) depois que a sua mudança for para a `main` e ele atualizar.

### 5. O que você **não** recebe (de propósito)
- `.env` da raiz, `SUPABASE_SERVICE_ROLE_KEY`, token do Supabase, chaves AWS e `C:\ViceScale\browser_sessions`.
  Quem precisa deles é o worker, que roda no PC do Renan. Passar esses segredos por chat/e-mail os expõe.
- Deploy das Edge Functions (`publicar-supabase.ps1`) e migrations (`supabase db push`): peça ao Renan, ou ele te
  dá acesso ao projeto Supabase pelo próprio painel (*Settings → Team*), sem compartilhar token.

### 6. O MCP do ViceScale
O `.mcp.json` aponta para caminhos do PC do Renan e precisa do worker local, então **não funciona no seu PC**.
Para operar o ViceScale, use o painel (parte A).
