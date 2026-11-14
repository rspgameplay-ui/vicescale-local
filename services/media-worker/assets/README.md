# Assets locais da edição dinâmica

Tudo opcional: sem arquivos aqui o worker usa SFX sintetizados (numpy) e o color grade por curvas.

- `sfx/<whoosh|boom|ding|pop|riser>/*.wav|mp3|ogg` — SFX livres (CC0) para substituir os sintetizados. Um é sorteado por evento.
- `music/*.mp3|wav` — trilhas livres (CC0/royalty-free) para o fundo nas intensidades `dynamic`/`insane`; as batidas (librosa) sincronizam os micro-cortes. Sem música, as batidas vêm do próprio áudio do corte.
- `luts/<nome>.cube` — LUT 3D; ative com `subtitle_style.dynamic.lut = "<nome>"`.

Depois de adicionar arquivos, rode `rebuild-worker.ps1` (os assets vão dentro da imagem).
