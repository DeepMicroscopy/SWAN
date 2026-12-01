<script setup lang="ts">
  import { computed, onBeforeUnmount, ref, watch } from 'vue';
  import { useRoute } from 'vue-router';
  import client from '@/client.ts';
  import type { DatasetFilePage } from '@/api.ts';
  import { type ErrorData, getError, setError } from '@/util/fetch-errors.ts';

  const route = useRoute<'/admin/datasets/[id]'>()
  const error = ref<ErrorData>(getError())

  const page = ref<DatasetFilePage | null>(null)
  const loading = ref(true)

  const solutions = ref<'all' | 'with' | 'without'>('all')
  const search = ref('')
  const pageNumber = ref(1)
  const patchSize = ref(160)

  const perPage = 60
  const pageCount = computed(() => Math.max(1, Math.ceil((page.value?.total ?? 0) / perPage)))

  let debounce: ReturnType<typeof setTimeout> | undefined
  onBeforeUnmount(() => clearTimeout(debounce))

  function load () {
    loading.value = true
    client.GET('/v1/datasets/{id}/files/', {
      params: {
        path: { id: route.params.id },
        query: {
          offset: (pageNumber.value - 1) * perPage,
          limit: perPage,
          solutions: solutions.value,
          q: search.value || undefined,
        },
      },
    })
      .then(result => {
        if (!result.response.ok) {
          setError(error.value, result.error, result.response)
          return
        }
        page.value = result.data as DatasetFilePage
      })
      .catch(err => console.log(err))
      .finally(() => { loading.value = false })
  }

  watch(solutions, () => { pageNumber.value = 1; load() })
  watch(search, () => {
    clearTimeout(debounce)
    debounce = setTimeout(() => { pageNumber.value = 1; load() }, 300)
  })
  watch(pageNumber, load)
  load()

  const preview = ref<DatasetFilePage['files'][number] | null>(null)
  const previewOpen = computed({
    get: () => preview.value !== null,
    set: v => { if (!v) preview.value = null },
  })

  function src (index: number) {
    return `/v1/datasets/${route.params.id}/${index}/`
  }
</script>

<template>
  <v-container fluid>
    <v-btn
      class="mb-2"
      prepend-icon="mdi-arrow-left"
      size="small"
      to="/admin/datasets"
      variant="text"
    >All datasets</v-btn>

    <div class="d-flex flex-wrap align-center ga-4 mb-4">
      <h2 class="text-h5">Dataset</h2>
      <v-btn-toggle
        v-model="solutions"
        color="primary"
        density="compact"
        mandatory
        variant="outlined"
      >
        <v-btn value="all">All</v-btn>
        <v-btn prepend-icon="mdi-school" value="with">With solution</v-btn>
        <v-btn prepend-icon="mdi-school-outline" value="without">Without</v-btn>
      </v-btn-toggle>
      <v-text-field
        v-model="search"
        class="flex-grow-0"
        clearable
        density="compact"
        hide-details
        label="File name"
        prepend-inner-icon="mdi-magnify"
        style="min-width: 220px"
      />
      <v-slider
        v-model="patchSize"
        class="flex-grow-0"
        density="compact"
        hide-details
        label="Size"
        max="400"
        min="64"
        step="8"
        style="min-width: 220px"
      />
      <span class="text-medium-emphasis">{{ page?.total ?? 0 }} images</span>
    </div>

    <v-progress-linear v-if="loading" indeterminate />

    <div
      class="d-flex flex-wrap ga-2"
    >
      <v-card
        v-for="f in page?.files ?? []"
        :key="f.index"
        :style="{ width: patchSize + 'px' }"
        variant="outlined"
        @click="preview = f"
      >
        <v-img
          aspect-ratio="1"
          class="bg-grey-lighten-3"
          cover
          :src="src(f.index)"
        />
        <v-card-text class="pa-1 text-caption text-truncate">
          <v-icon v-if="f.has_solution" color="success" size="x-small">mdi-school</v-icon>
          {{ f.name }}
        </v-card-text>
      </v-card>
    </div>

    <p v-if="!loading && page && page.files.length === 0" class="text-medium-emphasis">No images match.</p>

    <v-pagination
      v-if="pageCount > 1"
      v-model="pageNumber"
      class="mt-4"
      :length="pageCount"
      :total-visible="7"
    />

    <v-dialog v-model="previewOpen" max-width="720">
      <v-card v-if="preview" :subtitle="`#${preview.index}`" :title="preview.name">
        <v-img class="bg-grey-lighten-3" max-height="60vh" :src="src(preview.index)" />
        <v-card-text>
          <template v-if="preview.has_solution">
            <div v-if="preview.solution_choice" class="mb-2">
              <strong>Solution:</strong> {{ preview.solution_choice }}
            </div>
            <div v-if="preview.solution_text">{{ preview.solution_text }}</div>
            <div class="text-caption text-medium-emphasis mt-2">Studies: {{ preview.studies.join(', ') }}</div>
          </template>
          <span v-else class="text-medium-emphasis">No solution for this image.</span>
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn @click="preview = null">Close</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </v-container>

  <FetchError :code="error.code" :show="error.show" :text="error.text" @close="error.show = false" />
</template>
