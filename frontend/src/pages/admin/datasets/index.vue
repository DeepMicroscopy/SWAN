<script setup lang="ts">
  import { ref } from 'vue';
  import client from '@/client.ts';
  import type { DatasetSummary } from '@/api.ts';
  import { type ErrorData, getError, setError } from '@/util/fetch-errors.ts';

  const datasets = ref<DatasetSummary[]>([])
  const loading = ref(true)
  const error = ref<ErrorData>(getError())

  const dialog = ref(false)
  const title = ref('')
  const archive = ref<File | null>(null)
  const uploading = ref(false)

  function load () {
    loading.value = true
    client.GET('/v1/datasets/summary/')
      .then(result => {
        if (!result.response.ok) {
          setError(error.value, result.error, result.response)
          return
        }
        datasets.value = result.data as DatasetSummary[]
      })
      .catch(err => console.log(err))
      .finally(() => { loading.value = false })
  }

  onMounted(load)

  function upload () {
    if (!archive.value || !title.value) return
    const form = new FormData()
    form.append('title', title.value)
    form.append('archive', archive.value)

    uploading.value = true
    client.POST('/v1/datasets/', {
      // multipart: let the browser set the boundary
      body: {} as never,
      bodySerializer: () => form,
    })
      .then(result => {
        if (!result.response.ok) {
          const detail = result.error as unknown as Record<string, string[] | string> | undefined
          const first = detail ? Object.values(detail).flat()[0] : undefined
          setError(error.value, { detail: first ?? 'Upload failed' }, result.response)
          return
        }
        dialog.value = false
        title.value = ''
        archive.value = null
        load()
      })
      .catch(err => console.log(err))
      .finally(() => { uploading.value = false })
  }

  function formatDate (raw: string): string {
    return new Date(raw).toLocaleDateString('en-US', { year: 'numeric', month: 'numeric', day: 'numeric' })
  }
</script>

<template>
  <v-container max-width="1000">
    <div class="d-flex align-center mb-4">
      <h2 class="text-h5">Datasets</h2>
      <v-spacer />
      <v-btn color="primary" prepend-icon="mdi-upload" @click="dialog = true">Upload dataset</v-btn>
    </div>

    <v-progress-linear v-if="loading" indeterminate />

    <v-table v-else-if="datasets.length > 0" hover>
      <thead>
        <tr>
          <th>Title</th>
          <th class="text-right">Images</th>
          <th class="text-right">Studies</th>
          <th>Solutions</th>
          <th>Created</th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="d in datasets"
          :key="d.id"
          style="cursor: pointer"
          @click="$router.push({ name: '/admin/datasets/[id]', params: { id: d.id } })"
        >
          <td>{{ d.title }}</td>
          <td class="text-right">{{ d.file_count ?? '–' }}</td>
          <td class="text-right">{{ d.study_count }}</td>
          <td>
            <v-chip
              v-if="d.solution_count > 0"
              color="success"
              prepend-icon="mdi-school"
              size="small"
              variant="tonal"
            >
              {{ d.solution_count }} with solution
            </v-chip>
            <span v-else class="text-medium-emphasis">none</span>
          </td>
          <td>{{ formatDate(d.created_at) }}</td>
        </tr>
      </tbody>
    </v-table>

    <p v-else-if="!error.show" class="text-medium-emphasis">There are no datasets yet.</p>

    <v-dialog v-model="dialog" max-width="480" :persistent="uploading">
      <v-card title="Upload dataset">
        <v-card-text>
          <v-text-field v-model="title" label="Title" />
          <v-file-input
            v-model="archive"
            accept=".zip"
            label="Zip archive of images"
            prepend-icon="mdi-folder-zip"
          />
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn :disabled="uploading" @click="dialog = false">Cancel</v-btn>
          <v-btn
            color="primary"
            :disabled="!archive || !title"
            :loading="uploading"
            @click="upload"
          >Upload</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </v-container>

  <FetchError :code="error.code" :show="error.show" :text="error.text" @close="error.show = false" />
</template>
