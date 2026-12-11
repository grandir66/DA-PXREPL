import { defineStore } from 'pinia'
import authService, { eSecondoFattore, type LoginResponse, type SecondoFattore, type User } from '../services/auth'

export const useAuthStore = defineStore('auth', {
    state: () => ({
        user: JSON.parse(localStorage.getItem('user') || 'null') as User | null,
        token: localStorage.getItem('access_token') || null,
        isAuthenticated: !!localStorage.getItem('access_token'),
        realms: [] as any[],
    }),

    getters: {
        isAdmin: (state) => state.user?.role === 'admin',
        isOperator: (state) => ['admin', 'operator'].includes(state.user?.role || ''),
    },

    actions: {
        /**
         * Primo passo del login. Restituisce la sfida se serve il secondo
         * passaggio (verifica in due passaggi), altrimenti null: si è dentro.
         */
        async login(credentials: any): Promise<SecondoFattore | null> {
            const response = await authService.login(credentials)
            if (eSecondoFattore(response.data)) return response.data
            await this.salvaGettoni(response.data)
            return null
        },

        /** Salva i gettoni (login completo, o gettoni nuovi dopo un cambio della 2FA). */
        async salvaGettoni(dati: LoginResponse) {
            this.token = dati.access_token
            this.isAuthenticated = true
            localStorage.setItem('access_token', this.token || '')
            if (dati.refresh_token) {
                localStorage.setItem('refresh_token', dati.refresh_token)
            }
            await this.fetchUser()
        },

        async fetchUser() {
            try {
                const response = await authService.getMe()
                this.user = response.data
                localStorage.setItem('user', JSON.stringify(this.user))
                return this.user
            } catch (error) {
                this.logout()
            }
        },

        async fetchRealms() {
            try {
                const response = await authService.getRealms();
                this.realms = response.data;
            } catch (error) {
                console.error('Failed to fetch realms', error);
            }
        },

        logout() {
            this.user = null
            this.token = null
            this.isAuthenticated = false
            localStorage.removeItem('access_token')
            localStorage.removeItem('refresh_token')
            localStorage.removeItem('user')
            // router push handled in component or interceptor
        }
    }
})
