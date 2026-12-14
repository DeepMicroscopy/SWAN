<script setup lang="ts">
  import { computed, ref } from 'vue';
  import client from '@/client.ts';
  import type { Group, UserAdmin } from '@/api.ts';
  import { type ErrorData, getError, setError } from '@/util/fetch-errors.ts';

  interface Form {
    id: string | null
    username: string
    email: string
    password: string
    is_active: boolean
    is_staff: boolean
    groups: number[]
  }

  const users = ref<UserAdmin[]>([])
  const groups = ref<Group[]>([])
  const loading = ref(true)
  const search = ref('')
  const dialog = ref(false)
  const saving = ref(false)
  const form = ref<Form>(emptyForm())
  const error = ref<ErrorData>(getError())

  const headers = [
    { title: 'User', key: 'username' },
    { title: 'Groups', key: 'group_names', sortable: false },
    { title: 'Role', key: 'is_staff' },
    { title: 'Status', key: 'is_active' },
    { title: 'Answers', key: 'classified', align: 'end' as const },
    { title: 'Last activity', key: 'last_activity' },
    { title: '', key: 'actions', sortable: false },
  ]

  function emptyForm (): Form {
    return { id: null, username: '', email: '', password: '', is_active: true, is_staff: false, groups: [] }
  }

  function fail (result: { error?: unknown, response: Response }, fallback: string) {
    const detail = result.error as Record<string, unknown> | undefined
    const first = detail ? Object.entries(detail).map(([k, v]) => `${k}: ${[v].flat().join(' ')}`)[0] : undefined
    setError(error.value, { detail: first ?? fallback }, result.response)
  }

  function load () {
    loading.value = true
    Promise.all([client.GET('/v1/users/'), client.GET('/v1/groups/')])
      .then(([u, g]) => {
        if (!u.response.ok) return fail(u, 'Could not load users')
        users.value = u.data as UserAdmin[]
        if (g.response.ok) groups.value = g.data as Group[]
      })
      .catch(err => console.log(err))
      .finally(() => { loading.value = false })
  }

  onMounted(load)

  function edit (u: UserAdmin | null) {
    form.value = u
      ? { id: u.id, username: u.username, email: u.email ?? '', password: '', is_active: u.is_active ?? true, is_staff: u.is_staff ?? false, groups: [...(u.groups ?? [])] }
      : emptyForm()
    dialog.value = true
  }

  const canSave = computed(() => form.value.username.trim().length > 0
    && (form.value.password === '' || form.value.password.length >= 6))

  function save () {
    const f = form.value
    const body = {
      username: f.username,
      email: f.email,
      is_active: f.is_active,
      is_staff: f.is_staff,
      groups: f.groups,
      ...(f.password ? { password: f.password } : {}),
    }
    saving.value = true
    // the generated request types list read-only fields (id, classified, …) as required
    const request = f.id
      ? client.PATCH('/v1/users/{id}/', { params: { path: { id: f.id } }, body: body as never })
      : client.POST('/v1/users/', { body: body as never })
    request
      .then(result => {
        if (!result.response.ok) return fail(result, 'Could not save the user')
        dialog.value = false
        load()
      })
      .catch(err => console.log(err))
      .finally(() => { saving.value = false })
  }

  function impersonate (u: UserAdmin) {
    client.POST('/v1/auth/impersonate/', { body: { user: u.id } })
      .then(result => {
        if (!result.response.ok) return fail(result, 'Could not view as this user')
        // the session (and its CSRF token) changed: reload so the whole app starts as that user
        window.location.hash = '#/overview'
        window.location.reload()
      })
      .catch(err => console.log(err))
  }

  function toggleActive (u: UserAdmin) {
    client.PATCH('/v1/users/{id}/', { params: { path: { id: u.id } }, body: { is_active: !u.is_active } as never })
      .then(result => {
        if (!result.response.ok) return fail(result, 'Could not change the user')
        load()
      })
      .catch(err => console.log(err))
  }

  function formatTime (raw: string | null | undefined): string {
    return raw ? new Date(raw).toLocaleString('en-US', { dateStyle: 'medium', timeStyle: 'short' }) : '–'
  }
</script>

<template>
  <v-container max-width="1100">
    <div class="d-flex align-center ga-4 mb-4">
      <h2 class="text-h5">Users</h2>
      <v-spacer />
      <v-text-field
        v-model="search"
        class="flex-grow-0"
        clearable
        density="compact"
        hide-details
        label="Search"
        prepend-inner-icon="mdi-magnify"
        style="min-width: 240px"
      />
      <v-btn color="primary" prepend-icon="mdi-account-plus" @click="edit(null)">New user</v-btn>
    </div>

    <v-data-table
      density="comfortable"
      :headers="headers"
      hover
      :items="users"
      :loading="loading"
      :search="search"
    >
      <template #item.group_names="{ item }">
        <v-chip
          v-for="g in item.group_names"
          :key="g"
          class="mr-1"
          size="small"
          variant="outlined"
        >{{ g }}</v-chip>
      </template>
      <template #item.is_staff="{ item }">
        <v-chip v-if="item.is_staff" color="primary" size="small" variant="tonal">staff</v-chip>
        <v-chip v-else-if="item.is_superuser" color="primary" size="small" variant="tonal">superuser</v-chip>
        <span v-else class="text-medium-emphasis">reviewer</span>
      </template>
      <template #item.is_active="{ item }">
        <v-chip :color="item.is_active ? 'success' : 'grey'" size="small" variant="tonal">
          {{ item.is_active ? 'active' : 'inactive' }}
        </v-chip>
      </template>
      <template #item.last_activity="{ item }">{{ formatTime(item.last_activity) }}</template>
      <template #item.actions="{ item }">
        <v-btn
          v-if="item.is_active && !item.is_staff && !item.is_superuser"
          icon="mdi-account-eye"
          size="small"
          title="View the app as this user (read-only)"
          variant="text"
          @click="impersonate(item)"
        />
        <v-btn icon="mdi-pencil" size="small" variant="text" @click="edit(item)" />
        <v-btn
          :icon="item.is_active ? 'mdi-account-off' : 'mdi-account-check'"
          size="small"
          :title="item.is_active ? 'Deactivate' : 'Activate'"
          variant="text"
          @click="toggleActive(item)"
        />
      </template>
    </v-data-table>

    <v-dialog v-model="dialog" max-width="480" :persistent="saving">
      <v-card :title="form.id ? 'Edit user' : 'New user'">
        <v-card-text>
          <v-text-field v-model="form.username" autocomplete="off" label="Username" />
          <v-text-field v-model="form.email" autocomplete="off" label="Email" />
          <v-text-field
            v-model="form.password"
            autocomplete="new-password"
            :hint="form.id ? 'Leave empty to keep the current password' : 'At least 6 characters'"
            label="Password"
            persistent-hint
            type="password"
          />
          <v-select
            v-model="form.groups"
            chips
            class="mt-4"
            closable-chips
            item-title="name"
            item-value="id"
            :items="groups"
            label="Groups"
            multiple
          />
          <v-switch v-model="form.is_active" color="primary" hide-details label="Active" />
          <v-switch v-model="form.is_staff" color="primary" hide-details label="Staff (can use the administration)" />
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn :disabled="saving" @click="dialog = false">Cancel</v-btn>
          <v-btn
            color="primary"
            :disabled="!canSave"
            :loading="saving"
            @click="save"
          >Save</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </v-container>

  <FetchError :code="error.code" :show="error.show" :text="error.text" @close="error.show = false" />
</template>
