# ViceScale MCP — controle pelo chat do Claude

Servidor MCP local que deixa o Claude operar o ViceScale por texto:

| Ferramenta | O que faz |
|---|---|
| `status_servicos` | Worker e Supabase estão online? |
| `listar_projetos` / `listar_cortes` | Projetos, cortes, status, scores e descrição pronta |
| `gerar_cortes` | Cortes curtos (30-90s) ou vídeo longo (8-10 min) a partir de um link |
| `multiplicar_corte` | 2 a 20 variações de um corte (headline/template diferentes) |
| `gerar_video_faceless` | Vídeo sem rosto a partir de um tema (precisa de B-Roll) |
| `agendar_cortes` | Agenda em lote, N por dia numa janela de horário |
| `publicar_agora` | Publica um corte no próximo minuto |
| `listar_publicacoes` | Agendados, publicados e falhas |
| `buscar_videos_em_alta` | ViceScrap: vídeos mais vistos de uma busca/perfil/hashtag |
| `importar_para_broll` | Baixa vídeos para a Biblioteca de B-Roll |

Exemplos de pedidos: *"gera 5 cortes desse vídeo: https://..."*, *"faz 8 variações do corte com maior
score"*, *"agenda todos os cortes prontos no TikTok e no YouTube Shorts, 3 por dia a partir de amanhã"*.

## Instalação (já feita neste PC)

```powershell
python -m venv C:\ViceScale\mcp-venv
C:\ViceScale\mcp-venv\Scripts\python.exe -m pip install "mcp>=1.2,<2" httpx
```

O venv fica no C: (fora do Google Drive). As chaves são lidas de `apps/web/.env.local` e `.env`.

## Conectar

**Claude Code:** abra o Claude Code na pasta `H:\Meu Drive\script video gta 6`. O arquivo `.mcp.json` da raiz
registra o servidor; aprove o "vicescale" quando ele perguntar.

**Claude Desktop:** em Configurações → Desenvolvedor → Editar configuração, adicione dentro de `"mcpServers"`:

```json
"vicescale": {
  "command": "C:\\ViceScale\\mcp-venv\\Scripts\\python.exe",
  "args": ["H:\\Meu Drive\\script video gta 6\\services\\mcp\\vicescale_mcp.py"]
}
```

Reinicie o Claude Desktop. O ViceScale precisa estar aberto (atalho ViceScale) para gerar e publicar.
