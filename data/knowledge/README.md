# Knowledge Base

Bu klasördeki dosyalar her pipeline çalıştırmasında RAG indeksine dahil edilir.

## Kullanım

1. Marka rehberi, regülasyon özeti veya sektör notlarını `.md` / `.pdf` olarak buraya koyun.
2. Web Panel'den görev başlatın — `rag_index` fazında yeni/değişen dosyalar otomatik indekslenir.
3. `GET /api/rag/status` ile toplam dosya sayısını kontrol edin.

Dosyalar `data/uploads` ile birlikte taranır; hash değişmeyen dosyalar yeniden embed edilmez.
