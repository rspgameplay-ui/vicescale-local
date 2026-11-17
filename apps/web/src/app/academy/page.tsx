"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { cn } from "@/lib/utils";
import { CheckCircle2, GraduationCap, PlayCircle } from "lucide-react";

type Lesson = {
  id: string;
  module: string;
  title: string;
  minutes: number;
  goal: string;
  steps: string[];
  tips?: string[];
  cta?: { label: string; href: string };
};

const LESSONS: Lesson[] = [
  {
    id: "abrir",
    module: "Começando",
    title: "Abrindo a plataforma do jeito certo",
    minutes: 3,
    goal: "Deixar tudo ligado com um clique e saber se está funcionando.",
    steps: [
      "Dê dois cliques no atalho ViceScale da Área de Trabalho (ou em \"Abrir ViceScale.bat\" na pasta do projeto).",
      "Espere a janela mostrar \"Tudo pronto!\": ela sobe Docker, IA local, worker, túnel e o painel.",
      "No canto inferior esquerdo do painel, \"Worker local online\" em verde confirma que dá para gerar vídeos.",
      "Os clipes só são gerados e publicados com o PC ligado e o ViceScale aberto.",
    ],
    tips: ["Quando o disco C: cair abaixo de 20 GB, rode o manutencao.ps1 (botão direito > Executar com o PowerShell)."],
  },
  {
    id: "primeiro-corte",
    module: "Começando",
    title: "Seu primeiro lote de cortes",
    minutes: 5,
    goal: "Transformar um vídeo longo em vários Shorts prontos.",
    steps: [
      "Abra Templates Virais e escolha um formato (ex.: Vice City Neon). Ele preenche layout, legenda e quantidade.",
      "No Auto-Clipper, cole o link (YouTube, Twitch, Kick...) ou envie o arquivo do PC.",
      "Clique em Gerar: a IA transcreve, encontra os momentos de ouro (35-90s com início, meio e fim) e renderiza.",
      "Acompanhe no Editor de Cortes. Cada clipe mostra título, descrição, Mapa de Retenção e a validação de início/fim.",
    ],
    tips: ["Vídeos com bastante fala rendem cortes melhores: a IA escolhe os momentos pela transcrição."],
    cta: { label: "Ver Templates Virais", href: "/templates" },
  },
  {
    id: "editor",
    module: "Edição",
    title: "Ajustando um corte sem timeline",
    minutes: 4,
    goal: "Corrigir início/fim, legenda e gancho em segundos.",
    steps: [
      "No Editor, clique no clipe e role até \"Editar corte\".",
      "Mude início/fim, corrija palavras da legenda, troque o gancho, o template ou a posição da legenda.",
      "Clique em Re-renderizar: o vídeo novo substitui o anterior em poucos minutos.",
      "Use \"Copiar título + descrição\" para postar manualmente onde quiser.",
    ],
  },
  {
    id: "retencao",
    module: "Edição",
    title: "Como a edição de alta retenção funciona",
    minutes: 6,
    goal: "Entender o que a plataforma faz sozinha em cada corte.",
    steps: [
      "Hook de 3 segundos: corta cumprimentos (\"fala galera\") e começa na frase de impacto.",
      "Hard-cut pacing: a voz segue o vídeo todo; a imagem alterna tela limpa, zoom na ação e close no rosto a cada 2-4s.",
      "Áudio de estúdio: separa voz e jogo, baixa o jogo quando você fala (ducking), limpa ruído e entrega em -14 LUFS.",
      "Silêncios acima de 0,3s somem, com micro-fades para não ficar picotado.",
      "O Roteiro de Alternância no Editor mostra segundo a segundo cada decisão.",
    ],
  },
  {
    id: "scale",
    module: "Escala",
    title: "Multiplicador: 1 corte vira 20 testes",
    minutes: 4,
    goal: "Descobrir qual headline e qual formato performam melhor.",
    steps: [
      "Num clipe pronto, clique em Multiplicar.",
      "Escolha a quantidade (2-20), os templates, os layouts e as posições de legenda.",
      "Cada variação ganha headline, gancho e descrição com um ângulo diferente (curiosidade, polêmica, pergunta...).",
      "Poste as variações em dias diferentes e repita o ângulo que trouxer mais views.",
    ],
  },
  {
    id: "agenda",
    module: "Escala",
    title: "Agendamento automático no YouTube Shorts",
    minutes: 5,
    goal: "Deixar a semana inteira programada.",
    steps: [
      "Uma vez só: rode o conectar-redes.ps1 e faça login no YouTube Studio.",
      "Em Publicações > Agendamento em lote, escolha quantos posts por dia e a janela de horário.",
      "Selecione os clipes prontos e clique em Agendar: os horários são espaçados com variação natural.",
      "Acompanhe no calendário: amarelo agendado, azul publicando, verde publicado, vermelho falhou (com o motivo).",
    ],
    tips: ["3 Shorts por dia entre 12h e 21h é um bom começo. Constância vale mais que volume."],
    cta: { label: "Abrir Publicações", href: "/publicacoes" },
  },
  {
    id: "scrap",
    module: "Conteúdo",
    title: "ViceScrap: achar o que está em alta",
    minutes: 4,
    goal: "Pesquisar tendências e montar sua matéria-prima.",
    steps: [
      "Busque um termo (\"gta 6 leak\"), um @perfil ou uma #hashtag. Os resultados vêm ordenados por views.",
      "Selecione e escolha: Baixar para o PC, mandar para a Biblioteca de B-Roll ou Gerar cortes.",
      "Use os mais vistos como referência de tema, título e formato para os seus próprios vídeos.",
    ],
    cta: { label: "Abrir ViceScrap", href: "/scrap" },
  },
  {
    id: "repost",
    module: "Conteúdo",
    title: "ViceRepost com crédito e tradução",
    minutes: 5,
    goal: "Repostar com responsabilidade e no seu idioma.",
    steps: [
      "Manual: busque, selecione e clique em Repostar. A IA traduz a legenda, cria o título e adiciona o crédito do autor.",
      "Automático: crie regras (fonte, mínimo de views, posts por dia). O worker confere a cada 2 horas.",
      "Prefira criadores que autorizam repost: denúncias de direitos autorais podem derrubar o canal.",
    ],
    cta: { label: "Abrir ViceRepost", href: "/repost" },
  },
  {
    id: "pack",
    module: "Conteúdo",
    title: "Pack de vídeos de GTA 6 e Faceless",
    minutes: 5,
    goal: "Ter fundo de gameplay infinito para Split-Screen e vídeos sem rosto.",
    steps: [
      "Na Biblioteca de B-Roll, use Montar pack: ele baixa os mais vistos de cada busca e guarda no seu PC.",
      "Com B-Roll cadastrado, o Split-Screen e o Faceless sorteiam um vídeo diferente para cada clipe.",
      "No Faceless, digite um tema: a IA escreve o roteiro, narra e monta o vídeo com legenda.",
    ],
    cta: { label: "Abrir Biblioteca", href: "/library" },
  },
  {
    id: "mcp",
    module: "Automação",
    title: "Controlando tudo pelo Claude (MCP)",
    minutes: 3,
    goal: "Gerar, multiplicar e agendar só conversando.",
    steps: [
      "Abra o Claude Code na pasta H:\\Meu Drive\\script video gta 6 e aprove o servidor \"vicescale\".",
      "Peça em português: \"gera 5 cortes desse link\", \"faz 8 variações do melhor corte\", \"agenda os prontos 3 por dia\".",
      "Ele responde com o link do Editor para acompanhar.",
    ],
  },
];

export default function AcademyPage() {
  const [active, setActive] = useState(LESSONS[0].id);
  const [done, setDone] = useState<Set<string>>(new Set());
  useEffect(() => {
    try {
      setDone(new Set(JSON.parse(localStorage.getItem("vicescale-academy") ?? "[]")));
    } catch {
      /* sem storage: progresso só nesta sessão */
    }
  }, []);
  const lesson = LESSONS.find((l) => l.id === active) ?? LESSONS[0];
  const modules = [...new Set(LESSONS.map((l) => l.module))];

  const toggleDone = (id: string) =>
    setDone((prev) => {
      const n = new Set(prev);
      n.has(id) ? n.delete(id) : n.add(id);
      try {
        localStorage.setItem("vicescale-academy", JSON.stringify([...n]));
      } catch {
        /* sem storage: progresso só nesta sessão */
      }
      return n;
    });

  return (
    <div className="mx-auto max-w-6xl space-y-6 p-4 sm:p-6 lg:p-8">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight">
          <GraduationCap className="h-6 w-6 text-pink-500" />
          ViceScale Academy
        </h1>
        <p className="text-sm text-zinc-500">
          Aulas curtas para dominar cada recurso e escalar seu canal. {done.size} de {LESSONS.length} concluídas.
        </p>
        <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-zinc-800">
          <div className="h-full bg-gradient-to-r from-pink-500 to-rose-600" style={{ width: `${(done.size / LESSONS.length) * 100}%` }} />
        </div>
      </div>

      <div className="grid gap-6 lg:grid-cols-[280px_1fr]">
        <nav className="space-y-4">
          {modules.map((m) => (
            <div key={m} className="space-y-1">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-zinc-600">{m}</p>
              {LESSONS.filter((l) => l.module === m).map((l) => (
                <button
                  key={l.id}
                  type="button"
                  onClick={() => setActive(l.id)}
                  className={cn(
                    "flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm",
                    active === l.id ? "bg-pink-500/15 text-pink-200" : "text-zinc-400 hover:bg-zinc-900"
                  )}
                >
                  {done.has(l.id) ? <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" /> : <PlayCircle className="h-4 w-4 shrink-0" />}
                  <span className="flex-1">{l.title}</span>
                  <span className="text-[10px] text-zinc-600">{l.minutes}min</span>
                </button>
              ))}
            </div>
          ))}
        </nav>

        <article className="space-y-5 rounded-xl border border-zinc-800 bg-zinc-950/60 p-6">
          <div>
            <p className="text-xs text-pink-400">{lesson.module} · {lesson.minutes} min</p>
            <h2 className="text-xl font-bold text-zinc-100">{lesson.title}</h2>
            <p className="mt-1 text-sm text-zinc-400">Objetivo: {lesson.goal}</p>
          </div>
          <ol className="space-y-3">
            {lesson.steps.map((s, i) => (
              <li key={i} className="flex gap-3 text-sm text-zinc-200">
                <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-pink-500/20 text-xs font-bold text-pink-300">{i + 1}</span>
                <span className="pt-0.5">{s}</span>
              </li>
            ))}
          </ol>
          {lesson.tips && (
            <div className="rounded-lg border border-zinc-800 bg-zinc-900/60 p-3 text-xs text-zinc-400">
              {lesson.tips.map((t, i) => (
                <p key={i}>💡 {t}</p>
              ))}
            </div>
          )}
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => toggleDone(lesson.id)}
              className={cn(
                "rounded-md border px-3 py-1.5 text-sm",
                done.has(lesson.id) ? "border-emerald-500/40 text-emerald-300" : "border-zinc-700 text-zinc-300 hover:border-zinc-500"
              )}
            >
              {done.has(lesson.id) ? "✓ Concluída" : "Marcar como concluída"}
            </button>
            {lesson.cta && (
              <Link href={lesson.cta.href} className="rounded-md bg-pink-500/15 px-3 py-1.5 text-sm text-pink-200 hover:bg-pink-500/25">
                {lesson.cta.label} →
              </Link>
            )}
          </div>
        </article>
      </div>
    </div>
  );
}
