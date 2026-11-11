"use client";

export type UploadResult = { source_url: string; size: number; filename: string };

/** Envia um vídeo do PC para o worker local, com progresso (0-100). */
export function uploadVideo(file: File, onProgress: (pct: number) => void): Promise<UploadResult> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/worker/uploads?filename=${encodeURIComponent(file.name)}`);
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(Math.round((e.loaded / e.total) * 100));
    };
    xhr.onload = () => {
      try {
        const data = JSON.parse(xhr.responseText);
        if (xhr.status >= 200 && xhr.status < 300) resolve(data);
        else reject(new Error(data.error ?? data.detail ?? `Falha no upload (${xhr.status})`));
      } catch {
        reject(new Error(`Falha no upload (${xhr.status})`));
      }
    };
    xhr.onerror = () => reject(new Error("Conexão com o worker caiu durante o upload"));
    xhr.send(file);
  });
}
