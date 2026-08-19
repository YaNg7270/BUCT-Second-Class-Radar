package com.buct.secondclassradar.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import androidx.compose.runtime.Immutable
import com.buct.secondclassradar.AppContainer
import com.buct.secondclassradar.data.PairResult
import com.buct.secondclassradar.data.RadarRepository
import com.buct.secondclassradar.data.model.Brief
import com.buct.secondclassradar.data.model.BriefFilter
import com.buct.secondclassradar.data.model.applyFilter
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import retrofit2.HttpException

sealed interface Screen {
    data object Pairing : Screen
    data object Home : Screen
    data class Detail(val id: Long) : Screen
    data object Settings : Screen
}

data class UiStatus(
    val isBusy: Boolean = false,
    val message: String = "",
    val isOffline: Boolean = false,
)

@Immutable
data class HomeUiState(
    val briefs: List<Brief> = emptyList(),
    val filter: BriefFilter = BriefFilter(),
    val currentCount: Int = 0,
    val urgentCount: Int = 0,
    val checkedCount: Int = 0,
)

internal fun buildHomeUiState(items: List<Brief>, filter: BriefFilter): HomeUiState {
    val filtered = items.applyFilter(filter)
    return HomeUiState(
        briefs = filtered,
        filter = filter,
        currentCount = filtered.size,
        urgentCount = filtered.count(Brief::isUrgent),
        checkedCount = items.size,
    )
}

class RadarViewModel(
    private val repository: RadarRepository,
) : ViewModel() {
    private val filter = MutableStateFlow(BriefFilter())
    private val _screen = MutableStateFlow<Screen>(if (repository.isPaired()) Screen.Home else Screen.Pairing)
    private val _status = MutableStateFlow(UiStatus())

    val screen: StateFlow<Screen> = _screen
    val status: StateFlow<UiStatus> = _status
    val currentFilter: StateFlow<BriefFilter> = filter
    val homeUiState: StateFlow<HomeUiState> = combine(repository.briefs, filter, ::buildHomeUiState)
        .flowOn(Dispatchers.Default)
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), HomeUiState())
    val briefs: StateFlow<List<Brief>> = homeUiState
        .map { it.briefs }
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), emptyList())

    init {
        if (repository.isPaired()) {
            sync()
        }
    }

    fun pair(code: String) {
        viewModelScope.launch {
            _status.value = UiStatus(isBusy = true)
            when (val result = repository.pair(code)) {
                PairResult.Success -> {
                    repository.sync()
                    _status.value = UiStatus(message = "配对完成")
                    _screen.value = Screen.Home
                }
                is PairResult.Error -> _status.value = UiStatus(message = result.message)
            }
        }
    }

    fun sync() {
        viewModelScope.launch {
            _status.value = UiStatus(isBusy = true)
            repository.sync().onSuccess {
                _status.value = UiStatus(message = "已检查 $it 条简报")
            }.onFailure {
                if (it is HttpException && it.code() == 401) {
                    repository.clearPairing()
                    _screen.value = Screen.Pairing
                    _status.value = UiStatus(message = "设备令牌已失效，请重新配对")
                } else {
                    _status.value = UiStatus(message = "同步失败，正在显示离线内容", isOffline = true)
                }
            }
        }
    }

    fun openBrief(id: Long) {
        if (!repository.isPaired()) {
            _screen.value = Screen.Pairing
            _status.value = UiStatus(message = "请先完成设备配对")
            return
        }
        _screen.value = Screen.Detail(id)
        viewModelScope.launch {
            repository.refreshBrief(id).onFailure {
                if (it is HttpException && it.code() == 401) {
                    repository.clearPairing()
                    _screen.value = Screen.Pairing
                    _status.value = UiStatus(message = "设备令牌已失效，请重新配对")
                }
            }
        }
    }

    fun brief(id: Long) = repository.brief(id)

    fun mediaUrl(id: Long): String = repository.mediaUrl(id)

    fun token(): String? = repository.deviceToken()

    fun showHome() { _screen.value = Screen.Home }
    fun showSettings() { _screen.value = Screen.Settings }

    fun setLayer(layer: String?) { filter.value = filter.value.copy(layer = layer) }
    fun setSource(source: String?) { filter.value = filter.value.copy(source = source) }
    fun setDimension(dimension: String?) { filter.value = filter.value.copy(dimension = dimension) }
    fun setUrgentOnly(value: Boolean) { filter.value = filter.value.copy(urgentOnly = value) }
    fun setReviewOnly(value: Boolean) { filter.value = filter.value.copy(reviewOnly = value) }
    fun setWithin24h(value: Boolean) { filter.value = filter.value.copy(within24h = value) }
    fun clearFilters() { filter.value = BriefFilter() }

    fun clearPairing() {
        repository.clearPairing()
        _screen.value = Screen.Pairing
        _status.value = UiStatus(message = "已解除本机配对")
    }

    class Factory(private val container: AppContainer) : ViewModelProvider.Factory {
        @Suppress("UNCHECKED_CAST")
        override fun <T : ViewModel> create(modelClass: Class<T>): T {
            return RadarViewModel(
                repository = container.repository,
            ) as T
        }
    }
}
