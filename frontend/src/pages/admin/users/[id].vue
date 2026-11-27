<script setup lang="ts">
  import { computed, ref, watch } from 'vue';
  import { useRoute } from 'vue-router';
  import client from '@/client.ts';
  import type { UserAnswerPage, UserResults, UserStudyResult } from '@/api.ts';
  import { type ErrorData, getError, setError } from '@/util/fetch-errors.ts';

  const route = useRoute<'/admin/users/[id]'>()
  const error = ref<ErrorData>(getError())

  const results = ref<UserResults | null>(null)
  const loading = ref(true)

  const current = ref<UserStudyResult | null>(null)
  const answers = ref<UserAnswerPage | null>(null)
  const loadingAnswers = ref(false)
  const choice = ref<string | null>(null)
  const pageNumber = ref(1)
  const patchSize = ref(120)
  const perPage = 60
  const pageCount = computed(() => Math.max(1, Math.ceil((answers.value?.total ?? 0) / perPage)))

  // the colors the study's UI gives its answers are not part of this response, so use fixed ones per direction
  const colors: Record<string, string> = { left: '#1e88e5', right: '#e53935', up: '#43a047', down: '#fb8c00' }

  client.GET('/v1/users/{id}/results/', { params: { path: { id: route.params.id } } })
    .then(result => {
      if (!result.response.ok) {
        setError(error.value, result.error, result.response)
        return
      }
      results.value = result.data as UserResults
      // jump straight into the only (or the first) study
      const first = results.value.studies.find(s => s.classified > 0)
      if (first) open(first)
    })
    .catch(err => console.log(err))
    .finally(() => { loading.value = false })

  function open (study: UserStudyResult) {
    current.value = study
    choice.value = null
    pageNumber.value = 1
    loadAnswers()
  }

  function loadAnswers () {
    if (!current.value) return
    loadingAnswers.value = true
    client.GET('/v1/users/{id}/results/{study}/', {
      params: {
        path: { id: route.params.id, study: current.value.study },
        query: {
          offset: (pageNumber.value - 1) * perPage,
          limit: perPage,
          choice: (choice.value as 'left' | 'right' | 'up' | 'down' | null) ?? undefined,
        },
      },
    })
      .then(result => {
        if (!result.response.ok) {
          setError(error.value, result.error, result.response)
          return
        }
        answers.value = result.data as UserAnswerPage
      })
      .catch(err => console.log(err))
      .finally(() => { loadingAnswers.value = false })
  }

  watch(choice, () => { pageNumber.value = 1; loadAnswers() })
  watch(pageNumber, loadAnswers)

  function percent (s: UserStudyResult): number {
    return s.file_count > 0 ? Math.min(100, Math.round(100 * s.classified / s.file_count)) : 0
  }

  function formatTime (raw: string | null | undefined): string {
    return raw ? new Date(raw).toLocaleString('en-US', { dateStyle: 'medium', timeStyle: 'short' }) : 'not started'
  }

  function src (index: number | null | undefined): string {
    return `/v1/datasets/${answers.value?.dataset}/${index}/`
  }
</script>

<template>
  <v-container max-width="1200">
    <v-btn
      class="mb-2"
      prepend-icon="mdi-arrow-left"
      size="small"
      to="/admin/users"
      variant="text"
    >All users</v-btn>

    <v-progress-linear v-if="loading" indeterminate />

    <template v-if="results">
      <h2 class="text-h5 mb-4">Results of {{ results.username }}</h2>

      <p v-if="results.studies.length === 0" class="text-medium-emphasis">
        This user has no answers and no study is open to their groups.
      </p>

      <v-row>
        <v-col
          v-for="s in results.studies"
          :key="s.study"
          cols="12"
          md="6"
        >
          <v-card
            :color="current?.study === s.study ? 'primary' : undefined"
            :variant="current?.study === s.study ? 'tonal' : 'outlined'"
            @click="open(s)"
          >
            <v-card-title class="d-flex align-center">
              {{ s.title }}
              <v-spacer />
              <v-chip
                v-if="s.complete"
                color="success"
                prepend-icon="mdi-check"
                size="small"
                variant="tonal"
              >finished</v-chip>
            </v-card-title>
            <v-card-text>
              <v-progress-linear
                class="mb-2"
                :color="s.complete ? 'success' : 'primary'"
                height="10"
                :model-value="percent(s)"
                rounded
              />
              <div class="d-flex flex-wrap ga-2 mb-2">
                <v-chip size="small" variant="outlined">{{ s.classified }} / {{ s.file_count }} images</v-chip>
                <v-chip
                  v-for="a in s.answers"
                  :key="a.choice"
                  size="small"
                  :style="{ background: colors[a.choice], color: 'white' }"
                  variant="flat"
                >{{ a.label ?? a.choice }}: {{ a.count }}</v-chip>
              </div>
              <div class="text-caption text-medium-emphasis">last activity: {{ formatTime(s.last_activity) }}</div>
            </v-card-text>
          </v-card>
        </v-col>
      </v-row>

      <template v-if="current && current.classified > 0">
        <v-divider class="my-4" />

        <div class="d-flex flex-wrap align-center ga-4 mb-4">
          <h3 class="text-h6">Answers in "{{ current.title }}"</h3>
          <v-btn-toggle v-model="choice" color="primary" density="compact" variant="outlined">
            <v-btn v-for="a in current.answers" :key="a.choice" :value="a.choice">{{ a.label ?? a.choice }}</v-btn>
          </v-btn-toggle>
          <v-slider
            v-model="patchSize"
            class="flex-grow-0"
            density="compact"
            hide-details
            label="Size"
            max="300"
            min="64"
            step="8"
            style="min-width: 220px"
          />
          <span class="text-medium-emphasis">{{ answers?.total ?? 0 }} answers</span>
        </div>

        <v-progress-linear v-if="loadingAnswers" indeterminate />

        <div class="d-flex flex-wrap ga-2">
          <v-card
            v-for="a in answers?.answers ?? []"
            :key="a.index"
            :style="{ width: patchSize + 'px', borderColor: colors[a.choice], borderWidth: '3px' }"
            variant="outlined"
          >
            <v-img
              aspect-ratio="1"
              class="bg-grey-lighten-3"
              cover
              :src="src(a.dataset_index)"
            />
            <v-card-text class="pa-1 text-caption text-truncate" :title="`${a.file} · ${formatTime(a.date)}`">
              <v-icon :color="colors[a.choice]" size="x-small">mdi-circle</v-icon>
              {{ a.label ?? a.choice }}
            </v-card-text>
          </v-card>
        </div>

        <v-pagination
          v-if="pageCount > 1"
          v-model="pageNumber"
          class="mt-4"
          :length="pageCount"
          :total-visible="7"
        />
      </template>
    </template>
  </v-container>

  <FetchError :code="error.code" :show="error.show" :text="error.text" @close="error.show = false" />
</template>
