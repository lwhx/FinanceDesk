import {ref} from 'vue'

// Retain the user's range across views in this tab only.
export const windowDays=ref<7|14|30>(7)
