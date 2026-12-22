INSERT INTO storage.buckets(id,name,public,file_size_limit)
VALUES('upai-media','upai-media',false,52428800)
ON CONFLICT(id) DO UPDATE SET public=false,file_size_limit=EXCLUDED.file_size_limit;
