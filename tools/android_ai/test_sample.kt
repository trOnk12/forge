// Sample Kotlin file for testing android-ai
// Contains intentional issues: missing cancellation, potential NPE

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch

class UserViewModel(
    private val repository: UserRepository
) : ViewModel() {

    private val _users = MutableStateFlow<List<User>>(emptyList())
    val users: StateFlow<List<User>> = _users

    private var currentJob: Job? = null

    fun loadUsers() {
        currentJob = viewModelScope.launch {
            val result = repository.fetchUsers()
            _users.value = result  // missing error handling
        }
    }

    fun searchUsers(query: String) {
        viewModelScope.launch {
            // blocking call on main thread
            val filtered = repository.searchBlocking(query)
            _users.value = filtered
        }
    }

    fun getUser(id: String): User {
        return _users.value.find { it.id == id }!!  // force unwrap — NPE if not found
    }
}
