import { useMutation, useQueryClient } from '@tanstack/react-query'
import { type FormEvent, useState } from 'react'

import { UnauthorizedError } from '@/api/client'
import { uploadDocument } from '@/api/documents'
import { SessionExpired } from '@/components/SessionExpired'
import { Button } from '@/components/ui/button'
import { uploadErrorMessage } from '@/lib/errors'

/** Shown only to admins with can_upload; the API checks the same right on every upload (R36). */
export function UploadForm() {
  const queryClient = useQueryClient()
  const [file, setFile] = useState<File | null>(null)
  const [inputKey, setInputKey] = useState(0)
  const upload = useMutation({
    mutationFn: uploadDocument,
    onSuccess: async () => {
      setFile(null)
      setInputKey((key) => key + 1) // a new input element is the simple way to clear it
      await queryClient.invalidateQueries({ queryKey: ['documents'] })
    },
  })

  if (upload.error instanceof UnauthorizedError) return <SessionExpired />

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (file) upload.mutate(file)
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-2 rounded-lg border p-4 text-sm">
      <div className="flex flex-wrap items-center gap-3">
        <input
          key={inputKey}
          type="file"
          aria-label="Document file"
          accept=".md,.markdown,.pdf"
          onChange={(event) => setFile(event.target.files?.[0] ?? null)}
        />
        <Button type="submit" disabled={!file || upload.isPending}>
          Upload
        </Button>
      </div>
      <p className="text-muted-foreground">Markdown (.md, .markdown) or PDF.</p>
      {upload.isError && (
        <p role="alert" className="text-destructive">
          {uploadErrorMessage(upload.error)}
        </p>
      )}
    </form>
  )
}
