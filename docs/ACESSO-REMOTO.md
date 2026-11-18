# Acesso remoto do Yan ao ViceScale

O ViceScale roda no PC do Renan (painel, Redis, worker/autoscaler, publicador). O Yan usa tudo pelo
**navegador do PC dele**, pela rede privada **Tailscale**. Nada é aberto na internet e não há senha
para vazar: só quem está autorizado no Tailscale chega ao painel.

```
PC do Yan (navegador) ── Tailscale ──► PC do Renan :3000 (painel) ──► worker / Supabase
```

O painel já fala com o Supabase (nuvem) direto do navegador, e os uploads/ViceScrap passam pelo proxy
`/api/worker/*` do próprio painel, então **não precisa instalar nada além do Tailscale** no PC do Yan.

> **Passo a passo para o Yan:** [ONBOARDING-YAN.md](ONBOARDING-YAN.md). Este arquivo é o lado do Renan.

## Passo a passo

### 1. Renan (uma vez)

1. Abra o Tailscale no PC e faça login (hoje ele está em `NoState`, ou seja, deslogado).
2. PowerShell **como Administrador**:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\compartilhar-acesso.ps1
   ```
   Ele confere o Tailscale, libera no Firewall do Windows **só a porta 3000 e só para a faixa do Tailscale**
   e imprime o endereço do painel.
3. Convide o Yan (escolha **uma** opção) no painel https://login.tailscale.com/admin:
   - **Compartilhar só este PC (recomendado):** *Machines* → este PC → `⋯` → *Share* → e-mail do Yan.
     O Yan enxerga apenas esta máquina, não o resto da sua rede. Ele precisa de uma conta Tailscale própria
     (grátis) e aceitar o convite.
   - **Convidar como usuário da rede:** *Users* → *Invite external users*/*Invite users*.
4. **Trave as permissões (importante).** Em *Access controls*, deixe o Yan acessar **somente a porta 3000** do
   seu PC. Isso protege o Redis (porta 6379, que no modo nuvem escuta no IP Tailscale) e o resto. Exemplo
   (troque os e-mails e o nome do PC):
   ```json
   {
     "groups": { "group:vicescale": ["renan@exemplo.com", "yan@exemplo.com"] },
     "hosts":  { "pc-renan": "100.x.y.z" },
     "acls": [
       { "action": "accept", "src": ["renan@exemplo.com"], "dst": ["*:*"] },
       { "action": "accept", "src": ["yan@exemplo.com"],   "dst": ["pc-renan:3000"] }
     ]
   }
   ```
   (Se o seu ACL atual é o padrão "tudo liberado", acrescente a regra do Yan e remova o `*:*` para os demais.)
5. Deixe o **PC ligado e o ViceScale no ar** (atalho *ViceScale*, ou o modo sem cliques de
   [DEPLOY-NUVEM.md](DEPLOY-NUVEM.md)). Em *Machines* → este PC → *Disable key expiry*, para o acesso não cair
   depois de 180 dias.

### 2. Yan

1. Instale o Tailscale: https://tailscale.com/download e entre com o e-mail que o Renan convidou.
2. Aceite o convite do PC compartilhado (e-mail do Tailscale ou *Machines → Shared with you*).
3. Abra no navegador `http://<ip-ou-nome-do-pc-do-renan>:3000` (o Renan manda o endereço). Dica: salve como
   favorito ou "Instalar como app" no Chrome/Edge.
4. Se não abrir: confira se o Tailscale está **Connected** (ícone na bandeja) e peça ao Renan para ver se o PC
   dele está ligado e com o painel no ar (`http://127.0.0.1:3000/api/health`).

## O que funciona para o Yan, e o que não

| Funciona remoto | Observação |
|---|---|
| Auto-Clipper, Faceless, Editor, Multiplicador, Templates | Roda tudo no PC/GPU do Renan |
| Upload de vídeo, ViceScrap, ViceRepost, Biblioteca B-Roll | Upload do Yan sobe pela internet dele até o PC do Renan |
| Calendário e agendamento em **Publicações** | Os dados ficam no Supabase |
| Ver e baixar os cortes (player do Editor) | Os MP4 vêm do Storage do Supabase |

| Limitação | Por quê |
|---|---|
| **Pacote da semana** e **Baixar para o PC** gravam em `C:\ViceScale\downloads` do **PC do Renan** | Não chegam ao computador do Yan; peça ao Renan ou use o botão de baixar o MP4 do Editor |
| **Login nas redes / canais do YouTube** (`conectar-redes.ps1`) | A sessão do navegador mora no PC do Renan; o Renan conecta as contas |
| O publicador (Chrome) posta pelo PC do Renan | Ele precisa estar ligado e logado |
| **PC do Renan desligado = nada roda** | Jobs ficam na fila e a GPU AWS não liga |

## Segurança

- Sem porta aberta na internet: só a faixa `100.64.0.0/10` do Tailscale entra, e só na 3000.
- O painel **não tem login próprio**: quem está autorizado no Tailscale com acesso à 3000 usa tudo
  (agendar, apagar, publicar). Convide só gente de confiança.
- O segredo do worker (`WORKER_WEBHOOK_SECRET`) fica no servidor do painel; o navegador do Yan nunca o vê.
- Para revogar: remova o Yan em *Users*/*Share* do Tailscale e, se quiser, `.\compartilhar-acesso.ps1 -Remover`.
- Não passe ao Yan `.env`, chave `service_role`, token do Supabase nem `browser_sessions`: ele não precisa deles
  só para usar o painel. Se ele for **desenvolver** (mexer no código), aí sim: clone o repositório e use o
  próprio `.env` dele (veja a seção 12 do [README](../README.md)) apontando para o mesmo projeto Supabase.
