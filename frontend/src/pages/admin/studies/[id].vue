<script setup lang="ts">
  import { computed, onBeforeUnmount, ref, watch } from 'vue';
  import DOMPurify from 'dompurify';
  import MarkdownIt from 'markdown-it';
  import { useRoute } from 'vue-router';
  import client from '@/client.ts';
  import type { StudyAnswerPage, StudyProgress, UnansweredPage } from '@/api.ts';
  import { type ErrorData, getError, setError } from '@/util/fetch-errors.ts';

  const route = useRoute<'/admin/studies/[id]'>()
  const progress = ref<StudyProgress | null>(null)
  const error = ref<ErrorData>(getError())

  function load () {
    client.GET('/v1/studies/{id}/progress/', { params: { path: { id: route.params.id } } })
      .then(result => {
        if (!result.response.ok) {
          setError(error.value, result.error, result.response)
          return
        }

        progress.value = result.data as StudyProgress
      })
      .catch(err => console.log(err))
  }

  // ---- the individual answers, optionally of one reviewer / one answer only
  const answers = ref<StudyAnswerPage | null>(null)
  const loadingAnswers = ref(false)
  const reviewer = ref<string | null>(null)
  const choice = ref<string | null>(null)
  const pageNumber = ref(1)
  const patchSize = ref(120)
  const perPage = 60

  // the UI's own colors are not part of the progress response, so use fixed ones per direction
  const colors: Record<string, string> = { left: '#1e88e5', right: '#e53935', up: '#43a047', down: '#fb8c00' }

  function loadAnswers () {
    loadingAnswers.value = true
    client.GET('/v1/studies/{id}/answers/', {
      params: {
        path: { id: route.params.id },
        query: {
          user: reviewer.value ?? undefined,
          choice: (choice.value as 'left' | 'right' | 'up' | 'down' | null) ?? undefined,
          offset: (pageNumber.value - 1) * perPage,
          limit: perPage,
        },
      },
    })
      .then(result => {
        if (!result.response.ok) {
          setError(error.value, result.error, result.response)
          return
        }
        answers.value = result.data as StudyAnswerPage
      })
      .catch(err => console.log(err))
      .finally(() => { loadingAnswers.value = false })
  }

  // images the selected reviewer swiped past without a stored answer
  const view = ref<'answers' | 'skipped'>('answers')
  const skipped = ref<UnansweredPage | null>(null)
  const selectedReviewer = computed(() => progress.value?.reviewers.find(r => r.user === reviewer.value) ?? null)

  function loadSkipped () {
    if (!reviewer.value) return
    loadingAnswers.value = true
    client.GET('/v1/studies/{id}/unanswered/', {
      params: {
        path: { id: route.params.id },
        query: { user: reviewer.value, scope: 'skipped', offset: (pageNumber.value - 1) * perPage, limit: perPage },
      },
    })
      .then(result => {
        if (!result.response.ok) {
          setError(error.value, result.error, result.response)
          return
        }
        skipped.value = result.data as UnansweredPage
      })
      .catch(err => console.log(err))
      .finally(() => { loadingAnswers.value = false })
  }

  function reload () {
    if (view.value === 'skipped' && reviewer.value) loadSkipped()
    else loadAnswers()
  }

  function showReviewer (user: string | null) {
    reviewer.value = reviewer.value === user ? null : user
  }

  watch(reviewer, () => { view.value = 'answers' })
  watch([reviewer, choice, view], () => {
    // changing the filter while on page 3 would otherwise load a page that may not exist
    if (pageNumber.value === 1) reload()
    else pageNumber.value = 1
  })
  watch(pageNumber, reload)

  const total = computed(() => (view.value === 'skipped' ? skipped.value?.total : answers.value?.total) ?? 0)
  const pageCountShown = computed(() => Math.max(1, Math.ceil(total.value / perPage)))

  function src (index: number | null | undefined): string {
    return `/v1/datasets/${(view.value === 'skipped' ? skipped.value?.dataset : answers.value?.dataset)}/${index}/`
  }

  load()
  loadAnswers()
  // the reviewers keep working while this page is open
  const timer = setInterval(load, 30_000)
  onBeforeUnmount(() => clearInterval(timer))

  function formatDate (rawDate: string): string {
    return new Date(rawDate).toLocaleDateString('en-US', { year: 'numeric', month: 'numeric', day: 'numeric' });
  }

  function formatTime (rawDate: string | null | undefined): string {
    return rawDate ? new Date(rawDate).toLocaleString('en-US', { dateStyle: 'medium', timeStyle: 'short' }) : 'not started';
  }

  // descriptions are Markdown, as in the reviewers' view
  const md = new MarkdownIt()
  function formatMarkdown (text: string): string {
    return DOMPurify.sanitize(md.render(text))
  }

  function percent (classified: number, total: number): number {
    return total > 0 ? Math.min(100, Math.round(100 * classified / total)) : 0
  }
</script>

<template>
  <v-container max-width="900">
    <v-btn
      class="mb-2"
      prepend-icon="mdi-arrow-left"
      size="small"
      to="/admin/studies"
      variant="text"
    >All studies</v-btn>

    <v-progress-linear v-if="!progress && !error.show" indeterminate />

    <template v-if="progress">
      <h2 class="text-h5">{{ progress.title }}</h2>
      <div v-if="progress.description" class="text-medium-emphasis mt-1" v-html="formatMarkdown(progress.description)" />

      <div class="d-flex flex-wrap ga-2 my-4">
        <v-chip prepend-icon="mdi-account-group" variant="outlined">{{ progress.group ?? 'no group' }}</v-chip>
        <v-chip prepend-icon="mdi-image-multiple" variant="outlined">{{ progress.file_count }} images ({{ progress.dataset_title }})</v-chip>
        <v-chip prepend-icon="mdi-calendar" variant="outlined">{{ formatDate(progress.pub_date) }} – {{ formatDate(progress.end_date) }}</v-chip>
        <v-chip v-if="progress.anonymous" prepend-icon="mdi-incognito" variant="outlined">anonymous access</v-chip>
      </div>

      <v-card class="mb-4" title="Reviewers" variant="outlined">
        <v-list>
          <v-list-item
            v-for="r in progress.reviewers"
            :key="r.username"
            :active="reviewer !== null && reviewer === r.user"
            :disabled="!r.user"
            @click="showReviewer(r.user ?? null)"
          >
            <v-list-item-title>
              {{ r.username }}
              <v-chip
                v-if="r.skipped > 0"
                class="ml-2"
                color="warning"
                prepend-icon="mdi-alert"
                size="x-small"
                title="Swiped past without a stored answer: the swipe view counts these as done, the results do not have them"
                variant="flat"
              >{{ r.skipped }} skipped</v-chip>
            </v-list-item-title>
            <v-list-item-subtitle>last activity: {{ formatTime(r.last_activity) }}</v-list-item-subtitle>
            <div class="d-flex flex-wrap ga-1 mt-1">
              <v-chip
                v-for="a in r.answers"
                :key="a.choice"
                size="x-small"
                :style="{ background: colors[a.choice], color: 'white' }"
                variant="flat"
              >{{ a.label ?? a.choice }}: {{ a.count }}</v-chip>
            </div>
            <v-progress-linear
              class="mt-2"
              :color="r.complete ? 'success' : 'primary'"
              height="10"
              :model-value="percent(r.classified, progress.file_count)"
              rounded
            />
            <template #append>
              <v-chip :color="r.complete ? 'success' : undefined" size="small" variant="tonal">
                {{ r.complete ? 'finished' : `${r.classified} / ${progress.file_count}` }}
              </v-chip>
            </template>
          </v-list-item>
          <v-list-item v-if="progress.reviewers.length === 0">
            <v-list-item-title class="text-medium-emphasis">Nobody has started yet and the study has no group.</v-list-item-title>
          </v-list-item>
        </v-list>
      </v-card>

      <v-card class="mb-4" title="Answers so far" variant="outlined">
        <v-card-text class="d-flex flex-wrap ga-2">
          <v-chip v-for="a in progress.answers" :key="a.choice" variant="tonal">{{ a.label ?? a.choice }}: {{ a.count }}</v-chip>
          <span v-if="progress.answers.length === 0" class="text-medium-emphasis">No answers yet.</span>
        </v-card-text>
      </v-card>

      <v-card class="mb-4" variant="outlined">
        <v-card-title class="d-flex flex-wrap align-center ga-4">
          Answers
          <v-chip
            v-if="reviewer"
            closable
            size="small"
            @click:close="reviewer = null"
          >{{ progress.reviewers.find(r => r.user === reviewer)?.username }}</v-chip>
          <span v-else class="text-caption text-medium-emphasis">all reviewers – click a reviewer above to narrow down</span>
        </v-card-title>
        <v-card-text>
          <v-alert
            v-if="selectedReviewer && selectedReviewer.skipped > 0"
            class="mb-4"
            density="compact"
            type="warning"
            variant="tonal"
          >
            {{ selectedReviewer.username }} swiped through {{ selectedReviewer.position }} of {{ progress.file_count }}
            images, but {{ selectedReviewer.skipped }} of them have no stored answer.
            <template #append>
              <v-btn-toggle
                v-model="view"
                color="warning"
                density="compact"
                mandatory
                variant="outlined"
              >
                <v-btn value="answers">Answered</v-btn>
                <v-btn value="skipped">Skipped ({{ selectedReviewer.skipped }})</v-btn>
              </v-btn-toggle>
            </template>
          </v-alert>

          <div class="d-flex flex-wrap align-center ga-4 mb-4">
            <v-btn-toggle
              v-if="view === 'answers'"
              v-model="choice"
              color="primary"
              density="compact"
              variant="outlined"
            >
              <v-btn v-for="a in progress.answers" :key="a.choice" :value="a.choice">{{ a.label ?? a.choice }}</v-btn>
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
            <span class="text-medium-emphasis">{{ total }} {{ view === 'skipped' ? 'skipped images' : 'answers' }}</span>
          </div>

          <v-progress-linear v-if="loadingAnswers" indeterminate />

          <div v-if="view === 'skipped'" class="d-flex flex-wrap ga-2">
            <v-card
              v-for="i in skipped?.images ?? []"
              :key="i.index"
              :style="{ width: patchSize + 'px', borderColor: '#ffb300', borderWidth: '3px' }"
              variant="outlined"
            >
              <v-img
                aspect-ratio="1"
                class="bg-grey-lighten-3"
                cover
                :src="src(i.dataset_index)"
              />
              <v-card-text class="pa-1 text-caption text-truncate" :title="i.file">
                <v-icon color="warning" size="x-small">mdi-alert</v-icon>
                #{{ i.index }}
              </v-card-text>
            </v-card>
          </div>

          <div v-else class="d-flex flex-wrap ga-2">
            <v-card
              v-for="a in answers?.answers ?? []"
              :key="`${a.user}-${a.index}`"
              :style="{ width: patchSize + 'px', borderColor: colors[a.choice], borderWidth: '3px' }"
              variant="outlined"
            >
              <v-img
                aspect-ratio="1"
                class="bg-grey-lighten-3"
                cover
                :src="src(a.dataset_index)"
              />
              <v-card-text class="pa-1 text-caption text-truncate" :title="`${a.file} · ${a.username} · ${formatTime(a.date)}`">
                <v-icon :color="colors[a.choice]" size="x-small">mdi-circle</v-icon>
                {{ a.label ?? a.choice }}
                <div v-if="!reviewer" class="text-truncate text-medium-emphasis">{{ a.username }}</div>
              </v-card-text>
            </v-card>
          </div>

          <p v-if="view === 'answers' && !loadingAnswers && answers && answers.answers.length === 0" class="text-medium-emphasis">No answers.</p>

          <v-pagination
            v-if="pageCountShown > 1"
            v-model="pageNumber"
            class="mt-4"
            :length="pageCountShown"
            :total-visible="7"
          />
        </v-card-text>
      </v-card>

      <div class="d-flex flex-wrap ga-2">
        <v-btn :href="`/v1/export/${progress.study}/csv/`" prepend-icon="mdi-download" variant="tonal">Results (CSV)</v-btn>
        <v-btn :href="`/v1/export/${progress.study}/results/`" prepend-icon="mdi-code-json" target="_blank" variant="tonal">Results (JSON)</v-btn>
        <v-btn prepend-icon="mdi-microscope" :to="{ name: '/studies.[id].[[tag]]', params: { id: progress.study } }" variant="text">Take part</v-btn>
      </div>
      <p class="text-caption text-medium-emphasis mt-2">“Take part” opens the swipe view; it is only available to members of the study's group.</p>
    </template>
  </v-container>

  <FetchError :code="error.code" :show="error.show" :text="error.text" @close="error.show = false" />
</template>
