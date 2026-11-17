"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Button } from "@/components/ui/button";
import { Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from "@/components/ui/select";
import { createClient } from "@/lib/supabase/client";
import { dispatchJob } from "@/lib/dispatch";
import { TemplatePicker } from "@/components/studio/template-picker";
import { PositionPicker } from "@/components/studio/position-picker";
import {
  B_ROLL_CATEGORIES,
  DEFAULT_TEMPLATE,
  buildSubtitleStyle,
  type SubtitlePosition,
  type TemplateId,
} from "@/lib/templates";
import type { VoiceProfile } from "@/types/database";
import { Loader2, Sparkles, Upload } from "lucide-react";

const TOPIC_IDEAS = [
  "5 segredos escondidos no mapa de GTA 6",
  "Tudo que sabemos sobre Lucia e Jason",
  "Como Vice City mudou desde GTA Vice City",
  "Easter eggs do trailer de GTA 6",
  "Quanto custou fazer GTA 6",
];

export default function FacelessStudioPage() {
  const router = useRouter();
  const [topic, setTopic] = useState("");
  const [template, setTemplate] = useState<TemplateId>(DEFAULT_TEMPLATE);
  const [position, setPosition] = useState<SubtitlePosition>("auto");
  const [bRollCategory, setBRollCategory] = useState("GTA 6");
  const [voiceProfiles, setVoiceProfiles] = useState<VoiceProfile[]>([]);
  const [selectedVoiceId, setSelectedVoiceId] = useState<string>("");
  const [newVoiceName, setNewVoiceName] = useState("");
  const [sampleFile, setSampleFile] = useState<File | null>(null);
  const [uploadingVoice, setUploadingVoice] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  const [samplePreview, setSamplePreview] = useState<string | null>(null);

  useEffect(() => {
    const profile = voiceProfiles.find((v) => v.id === selectedVoiceId);
    if (!profile?.sample_storage_path) {
      setSamplePreview(null);
      return;
    }
    createClient()
      .storage.from("voice_samples")
      .createSignedUrl(profile.sample_storage_path, 3600)
      .then(({ data }) => setSamplePreview(data?.signedUrl ?? null));
  }, [selectedVoiceId, voiceProfiles]);

  useEffect(() => {
    const fetchVoices = async () => {
      const supabase = createClient();
      const { data } = await supabase.from("voice_profiles").select("*").order("created_at", { ascending: false });
      if (data) setVoiceProfiles(data as VoiceProfile[]);
    };
    fetchVoices();
  }, []);

  const handleUploadVoiceSample = async () => {
    if (!sampleFile || !newVoiceName.trim()) {
      toast.error("Dê um nome ao perfil e selecione um áudio de 6-10s");
      return;
    }

    setUploadingVoice(true);
    try {
      const supabase = createClient();
      const ext = sampleFile.name.split(".").pop()?.toLowerCase().replace(/[^a-z0-9]/g, "") || "wav";
      const storagePath = `${crypto.randomUUID()}.${ext}`;

      const { error: uploadError } = await supabase.storage
        .from("voice_samples")
        .upload(storagePath, sampleFile);
      if (uploadError) throw uploadError;

      const { data: profile, error: insertError } = await supabase
        .from("voice_profiles")
        .insert({
          name: newVoiceName.trim(),
          language: "pt-BR",
          sample_storage_path: storagePath,
          engine: "xtts_v2",
        })
        .select("*")
        .single();
      if (insertError) throw insertError;

      setVoiceProfiles((prev) => [profile as VoiceProfile, ...prev]);
      setSelectedVoiceId(profile.id);
      setNewVoiceName("");
      setSampleFile(null);
      toast.success("Perfil de voz clonado criado!");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Erro ao enviar amostra de voz");
    } finally {
      setUploadingVoice(false);
    }
  };

  const handleSubmit = async () => {
    if (!topic.trim()) {
      toast.error("Descreva o tema do roteiro faceless");
      return;
    }

    setSubmitting(true);
    try {
      const result = await dispatchJob({
        job_type: "faceless_generator",
        script_topic: topic.trim(),
        b_roll_category: bRollCategory,
        voice_profile_id: selectedVoiceId || undefined,
        subtitle_style: buildSubtitleStyle(template, position),
      });
      toast.success("Roteiro e narração enfileirados!");
      router.push(`/editor?project=${result.project_id}`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Erro ao disparar job");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="mx-auto max-w-3xl space-y-6 p-4 sm:p-6 lg:p-8">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight">
          <Sparkles className="h-6 w-6 text-pink-500" />
          Faceless & Clonagem
        </h1>
        <p className="text-sm text-zinc-500">
          Gere vídeos do zero com roteiro de IA local e narração em voz clonada.
        </p>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>1. Tema do Roteiro</CardTitle>
          <CardDescription>Ex: curiosidades de GTA 6, histórias ocultas, finanças, mistérios.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <Input
            placeholder="Ex: 5 segredos escondidos no mapa de GTA 6"
            value={topic}
            onChange={(e) => setTopic(e.target.value)}
          />
          <div className="flex flex-wrap gap-2">
            {TOPIC_IDEAS.map((idea) => (
              <button
                key={idea}
                type="button"
                onClick={() => setTopic(idea)}
                className="rounded-full border border-zinc-800 px-3 py-1 text-xs text-zinc-400 transition-colors hover:border-pink-500/50 hover:text-pink-300"
              >
                {idea}
              </button>
            ))}
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>2. Categoria de B-Roll</CardTitle>
        </CardHeader>
        <CardContent>
          <Select value={bRollCategory} onValueChange={setBRollCategory}>
            <SelectTrigger>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {B_ROLL_CATEGORIES.map((c) => (
                <SelectItem key={c} value={c}>
                  {c}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>3. Voz</CardTitle>
          <CardDescription>
            Use a voz neural padrão ou clone a sua com uma amostra limpa de 6 a 15 segundos (sem música).
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <Select value={selectedVoiceId || "default"} onValueChange={(v) => setSelectedVoiceId(v === "default" ? "" : v)}>
            <SelectTrigger>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="default">Voz padrão (Antonio, PT-BR)</SelectItem>
              {voiceProfiles.map((v) => (
                <SelectItem key={v.id} value={v.id}>
                  {v.name} — voz clonada
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          {samplePreview && (
            <audio controls src={samplePreview} className="h-9 w-full">
              Amostra da voz
            </audio>
          )}

          <div className="rounded-lg border border-dashed border-zinc-800 p-4">
            <p className="mb-3 text-xs font-medium text-zinc-500">Ou crie um novo perfil de voz:</p>
            <div className="flex flex-col gap-3 sm:flex-row">
              <Input
                placeholder="Nome do perfil (ex: Minha Voz PT-BR)"
                value={newVoiceName}
                onChange={(e) => setNewVoiceName(e.target.value)}
              />
              <input
                type="file"
                accept="audio/*"
                onChange={(e) => setSampleFile(e.target.files?.[0] ?? null)}
                className="text-xs text-zinc-400"
              />
              <Button variant="outline" onClick={handleUploadVoiceSample} disabled={uploadingVoice}>
                {uploadingVoice ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
                Enviar
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>4. Template</CardTitle>
          <CardDescription>Estilo da legenda, gancho no topo e barra de progresso.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <TemplatePicker value={template} onChange={setTemplate} />
          <div className="space-y-2">
            <p className="text-xs font-medium text-zinc-400">Posição da legenda</p>
            <PositionPicker value={position} onChange={setPosition} />
          </div>
        </CardContent>
      </Card>

      <Button size="lg" className="w-full" onClick={handleSubmit} disabled={submitting}>
        {submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
        {submitting ? "Gerando..." : "Gerar Vídeo Faceless"}
      </Button>
    </div>
  );
}
